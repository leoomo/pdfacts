"""max_forms_per_page: what PDFium would parse for a page, counted by QPDF first.

Each file is built with the byte-level builder; the counts expected are what
the construction draws (AGENTS.md, rule 2), under the counting rules of
docs/conventions.md, "Limits".
"""

from __future__ import annotations

import itertools
import warnings
import zlib

import pytest

import pdfacts
from pdfacts import LimitExceededError, Limits, LimitUncheckedError, UnknownReason
from pdfacts.backends import pdfium
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream

JUNK_ACCEPTED = 1024


def form(content: bytes, resources: bytes = b"", extra: bytes = b"") -> bytes:
    entries = b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
    if resources:
        entries += b" /Resources " + resources
    return stream(content, entries + extra)


def page_file(
    content: bytes,
    resources: bytes = b"<< >>",
    objects: dict[int, bytes] | None = None,
    *,
    annots: bytes = b"",
    pages_resources: bytes = b"",
) -> bytes:
    """A one-page file; `resources` on the page, or on /Pages when `pages_resources` is given."""
    pages = b"<< /Type /Pages /Kids [4 0 R] /Count 1 %s>>" % (
        b"/Resources " + pages_resources + b" " if pages_resources else b""
    )
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] %s/Contents 5 0 R %s>>" % (
        b"" if pages_resources else b"/Resources " + resources + b" ",
        b"/Annots " + annots + b" " if annots else b"",
    )
    whole = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: pages, 4: page, 5: stream(content)}
    whole.update(objects or {})
    return build(whole, 1)


def chain(first: int, count: int, twice: bool) -> dict[int, bytes]:
    """`count` forms from object `first` on, each drawing the next as /Fx (twice or once)."""
    out = {}
    for i in range(count):
        if i == count - 1:
            out[first + i] = form(b"0 0 m 10 0 l S")
        else:
            draws = b" /Fx Do /Fx Do" if twice else b" /Fx Do"
            out[first + i] = form(
                b"0 0 m 10 0 l S" + draws, b"<< /XObject << /Fx %d 0 R >> >>" % (first + i + 1)
            )
    return out


FX = b"<< /XObject << /Fx 10 0 R >> >>"
LINE = form(b"0 0 m 10 0 l S")
TYPE3 = (
    b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 100 100] /FontMatrix [0.01 0 0 0.01 0 0]"
    b" /CharProcs << /a 62 0 R /b 66 0 R >> /Encoding << /Differences [97 /a /b] >>"
    b" /FirstChar 97 /LastChar 98 /Widths [100 100] %s>>"
)
CELL = b"/BBox [0 0 100 100] /XStep 100 /YStep 100 /Resources << /XObject << /Fx 10 0 R >> >>"
PATTERN = b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 " + CELL
UNCOLOURED = b"/Type /Pattern /PatternType 1 /PaintType 2 /TilingType 1 " + CELL
GROUP = (
    b"/Type /XObject /Subtype /Form /BBox [0 0 100 100] /Group << /S /Transparency"
    b" /CS /DeviceGray >> /Resources << /XObject << /Fx 10 0 R >> >>"
)
IMAGE = (
    b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8"
)
SQUARE = b"<< /Type /Annot /Subtype /Square %s/Rect [0 0 100 100] /AP << /N 10 0 R >> >>"
SOFT_MASK = b"<< /ExtGState << /G1 << /SMask << /S /Luminosity /G 64 0 R >> >> >> >>"
TYPE3_RESOURCES = b"/Resources << /XObject << /Fx 10 0 R >> >> "
# A Type 3 font the page can reach counts each code, 256, and the parse more
# PDFium was measured to make where it loads them all, each as its largest
# glyph (#266).
ALL_CODES = 256 + 1


# --- 1: each way PDFium parses more, refused before PDFium loads the page -------------


def bombs() -> dict[str, tuple[bytes, int]]:
    """Name: (file, count). 2^18 - 1 forms for the chain of 18; 2^41 - 1 for a form
    drawing itself twice, drawn at depth 1 and parsed down to depth 40."""
    chain18 = chain(10, 18, twice=True)
    return {
        "a chain of 18 forms, each drawing the next twice": (
            page_file(b"/Fx Do", FX, chain18),
            2**18 - 1,
        ),
        "a form drawing itself twice": (
            page_file(b"/Fx Do", FX, {10: form(b"/Fx Do /Fx Do", FX)}),
            2**41 - 1,
        ),
        "a form without /Resources drawing itself twice through the page's": (
            page_file(b"/Fx Do", FX, {10: form(b"/Fx Do /Fx Do")}),
            2**41 - 1,
        ),
        "the chain in an annotation's appearance": (
            page_file(b"", b"<< >>", {**chain18, 60: SQUARE % b""}, annots=b"[60 0 R]"),
            2**18 - 1,
        ),
        "the chain in a hidden annotation's appearance": (
            page_file(b"", b"<< >>", {**chain18, 60: SQUARE % b"/F 2 "}, annots=b"[60 0 R]"),
            2**18 - 1,
        ),
        "the chain in a tiling pattern that is used": (
            page_file(
                b"/Pattern cs /P1 scn 0 0 100 100 re f",
                b"<< /Pattern << /P1 61 0 R >> >>",
                {**chain18, 61: stream(b"/Fx Do", PATTERN)},
            ),
            1 + 2**18 - 1,
        ),
        "the chain in a soft mask that is used": (
            page_file(
                b"/G1 gs 0 0 100 100 re f",
                SOFT_MASK,
                {**chain18, 64: stream(b"/Fx Do", GROUP)},
            ),
            1 + 2**18 - 1,
        ),
    }


@pytest.mark.parametrize("name", list(bombs()))
def test_a_page_that_makes_pdfium_parse_too_much_is_refused_before_pdfium_loads_it(
    monkeypatch, name
):
    data, count = bombs()[name]

    def must_not_run(*args, **kwargs):
        raise AssertionError("PDFium loaded the page")

    monkeypatch.setattr(pdfium.PdfiumDocument, "_read_page", must_not_run)
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10_000)) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_forms_per_page",
        10_000,
        count,
    )


# --- 2: the counting rules, pinned where the limit is the count and one less -------


def exact() -> dict[str, tuple[bytes, int]]:
    return {
        "one form drawn three times": (page_file(b"/Fx Do /Fx Do /Fx Do", FX, {10: LINE}), 3),
        "an image and an unknown name are not forms": (
            page_file(
                b"/Im Do /Nope Do /Fx Do /Fx Do",
                b"<< /XObject << /Fx 10 0 R /Im 11 0 R >> >>",
                {10: LINE, 11: stream(b"\x00", IMAGE)},
            ),
            2,
        ),
        "a chain of 45 forms, each drawing the next once: drawn to depth 41, parsed to 40": (
            page_file(b"/Fx Do", FX, chain(10, 45, twice=False)),
            41,
        ),
        "a form without /Resources takes those of the form that draws it": (
            # The page's /X draws two more forms (3); A's /X draws none (1).
            page_file(
                b"/A Do",
                b"<< /XObject << /A 10 0 R /X 20 0 R >> >>",
                {
                    10: form(b"/B Do", b"<< /XObject << /B 11 0 R /X 21 0 R >> >>"),
                    11: form(b"/X Do"),
                    20: form(b"/Y Do /Y Do", b"<< /XObject << /Y 22 0 R >> >>"),
                    21: LINE,
                    22: LINE,
                },
            ),
            3,
        ),
        "resources inherited from /Pages": (
            page_file(
                b"/Fx Do",
                pages_resources=FX,
                objects={10: form(b"/Gx Do", b"<< /XObject << /Gx 11 0 R >> >>"), 11: LINE},
            ),
            2,
        ),
        "a tiling pattern set twice and filled three times, one named and never used": (
            page_file(
                b"/Pattern cs /P1 scn 0 0 100 100 re f 0 100 100 100 re f /P1 scn 0 200 10 10 re f",
                b"<< /Pattern << /P1 61 0 R /P2 67 0 R >> >>",
                {10: LINE, 61: stream(b"/Fx Do", PATTERN), 67: stream(b"/Fx Do", PATTERN)},
            ),
            1 + 1,
        ),
        "an uncoloured pattern: its name is the last operand": (
            page_file(
                b"/CS1 cs 0.5 /P1 scn 0 0 100 100 re f",
                b"<< /ColorSpace << /CS1 [/Pattern /DeviceGray] >> /Pattern << /P1 61 0 R >> >>",
                {10: LINE, 61: stream(b"/Fx Do", UNCOLOURED)},
            ),
            1 + 1,
        ),
        "a soft mask set twice": (
            page_file(
                b"/G1 gs 0 0 100 100 re f /G1 gs",
                SOFT_MASK,
                {10: LINE, 64: stream(b"/Fx Do", GROUP)},
            ),
            1 + 1,
        ),
        "a Type 3 font selected twice: once, each code as its largest glyph": (
            page_file(
                b"BT /T3 12 Tf (a) Tj /T3 10 Tf (ab) Tj ET",
                b"<< /Font << /T3 63 0 R >> >>",
                {
                    62: stream(b"100 0 0 0 100 100 d1 0 0 100 100 re f"),
                    66: stream(b"100 0 0 0 100 100 d1"),
                    63: TYPE3 % TYPE3_RESOURCES,
                },
            ),
            ALL_CODES * 1,
        ),
        "two annotations sharing one appearance, one hidden: each counts": (
            page_file(
                b"",
                b"<< >>",
                {
                    10: form(b"/Fx Do", b"<< /XObject << /Fx 11 0 R >> >>"),
                    11: LINE,
                    60: SQUARE % b"",
                    65: SQUARE % b"",
                    69: SQUARE % b"/F 2 ",
                },
                annots=b"[60 0 R 65 0 R 69 0 R]",
            ),
            3 * (1 + 1),
        ),
        "every state of /N counts, whichever PDFium selects": (
            # /AS names a state, names none, or is absent (PDFium then takes
            # the field's /V or /Off); each dictionary has two states.
            page_file(
                b"",
                b"<< >>",
                {
                    10: form(b"/Fx Do", b"<< /XObject << /Fx 11 0 R >> >>"),
                    11: LINE,
                    60: WIDGET % b"/AS /On ",
                    65: WIDGET % b"/AS /Yes ",
                    69: WIDGET % b"",
                },
                annots=b"[60 0 R 65 0 R 69 0 R]",
            ),
            3 * 2 * (1 + 1),
        ),
        "a stroking pattern": (
            page_file(
                b"/Pattern CS /P1 SCN 0 0 m 100 0 l S",
                b"<< /Pattern << /P1 61 0 R >> >>",
                {10: LINE, 61: stream(b"/Fx Do", PATTERN)},
            ),
            1 + 1,
        ),
        "a page without /Type, its /Contents two streams": (
            build(
                {
                    1: b"<< /Type /Catalog /Pages 2 0 R >>",
                    2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
                    4: b"<< /Parent 2 0 R /MediaBox [0 0 400 300] /Resources "
                    + FX
                    + b" /Contents [5 0 R 6 0 R] >>",
                    # The name ends one stream, the operator begins the next.
                    5: stream(b"/Fx Do /Fx"),
                    6: stream(b"Do"),
                    10: LINE,
                },
                1,
            ),
            2,
        ),
        "a form without /Resources, drawn by two forms with other resources: A then B": (
            page_file(b"/A Do /B Do", AB, TWO_CONTEXTS),
            TWO_CONTEXTS_COUNT,
        ),
        "the same, B then A": (page_file(b"/B Do /A Do", AB, TWO_CONTEXTS), TWO_CONTEXTS_COUNT),
        "an appearance starts at depth 0: a chain of 45, each drawing the next once": (
            page_file(
                b"", b"<< >>", {**chain(10, 45, twice=False), 60: SQUARE % b""}, annots=b"[60 0 R]"
            ),
            # The appearance, forms at depths 1 to 40, one at 41 not parsed.
            1 + 40 + 1,
        ),
        "a tiling pattern starts at depth 0, used at depth 39": (
            page_file(
                b"/Fx Do",
                FX,
                at_depth_39(
                    b"/Pattern cs /P1 scn 0 0 10 10 re f",
                    {b"/Pattern << /P1 61 0 R >>": {61: stream(b"/Z1 Do", PATTERN_Z)}},
                ),
            ),
            39 + CHAIN_45,
        ),
        "a soft mask starts at depth 0, used at depth 39": (
            page_file(
                b"/Fx Do",
                FX,
                at_depth_39(
                    b"/G1 gs",
                    {
                        b"/ExtGState << /G1 << /SMask << /S /Luminosity /G 64 0 R >> >> >>": {
                            64: stream(b"/Z1 Do", GROUP_Z)
                        }
                    },
                ),
            ),
            39 + CHAIN_45,
        ),
    }


WIDGET = (
    b"<< /Type /Annot /Subtype /Widget /FT /Btn /T (c) /Rect [0 0 10 10] %s"
    b"/AP << /N << /On 10 0 R /M#F6 10 0 R >> >> >>"
)
# A and B each draw C, which has no /Resources and draws /X: A's /X draws two
# lines (3), B's /X is a line (1). A = 1 + (1 + 3), B = 1 + (1 + 1).
AB = b"<< /XObject << /A 20 0 R /B 21 0 R >> >>"
TWO_CONTEXTS = {
    20: form(b"/C Do", b"<< /XObject << /C 22 0 R /X 23 0 R >> >>"),
    21: form(b"/C Do", b"<< /XObject << /C 22 0 R /X 24 0 R >> >>"),
    22: form(b"/X Do"),
    23: form(b"/Y Do /Y Do", b"<< /XObject << /Y 25 0 R >> >>"),
    24: LINE,
    25: LINE,
}
TWO_CONTEXTS_COUNT = (1 + (1 + 3)) + (1 + (1 + 1))
# Z1 (80) heads a chain of 45 forms, each drawing the next once. A stream at
# depth 0 that draws Z1: itself, forms at depths 1 to 40, one at 41 not parsed.
# Glyph 62 and the chain it draws, which starts at depth 1: 41 levels.
CHAIN_45 = 1 + 40 + 1
PATTERN_Z = (
    b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 100 100]"
    b" /XStep 100 /YStep 100 /Resources << /XObject << /Z1 80 0 R >> >>"
)
GROUP_Z = (
    b"/Type /XObject /Subtype /Form /BBox [0 0 100 100] /Group << /S /Transparency"
    b" /CS /DeviceGray >> /Resources << /XObject << /Z1 80 0 R >> >>"
)


def at_depth_39(content: bytes, uses: dict[bytes, dict[int, bytes]]) -> dict[int, bytes]:
    """Forms 10 to 48, each drawing the next once as /Fx; 48, at depth 39, runs `content`
    with the resources in `uses`; Z1 (80) heads a chain of 45."""
    objects = chain(10, 39, twice=False)
    ((entry, extra),) = uses.items()
    objects[48] = form(content, b"<< " + entry + b" >>")
    objects.update(extra)
    objects.update(chain(80, 45, twice=False))
    return objects


@pytest.mark.parametrize("name", list(exact()))
def test_the_count_follows_what_pdfium_parses(name):
    data, count = exact()[name]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=count)) as document:
        document.pages[0]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=count - 1)) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.found == count


# --- 3 to 5: when it is counted -----------------------------------------------------


def test_without_the_limit_nothing_is_counted(monkeypatch):
    def must_not_run(*args, **kwargs):
        raise AssertionError("counted")

    monkeypatch.setattr(QpdfDocument, "parsed_streams", must_not_run)
    data, _ = exact()["one form drawn three times"]
    with pdfacts.open(data) as document:
        document.pages[0].render(0.25)
        pdfacts.widgets(document, 0)


def test_each_page_is_counted_once(monkeypatch):
    calls = []
    real = QpdfDocument.parsed_streams

    def counting(self, index):
        calls.append(index)
        return real(self, index)

    monkeypatch.setattr(QpdfDocument, "parsed_streams", counting)
    data, _ = exact()["one form drawn three times"]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=3)) as document:
        document.pages[0].render(0.25)
        document.pages[0].render(0.5)
        pdfacts.widgets(document, 0)
    assert calls == [0]


def test_rendering_and_annotation_reads_are_guarded_too():
    data, _ = bombs()["a chain of 18 forms, each drawing the next twice"]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10_000)) as document:
        with pytest.raises(LimitExceededError):
            document._render(0, scale=0.25, crop=(0, 0, 0, 0), rgb=False)
        with document._access() as access:
            with pytest.raises(LimitExceededError):
                access.pdfium_annotation_count(0)
            with pytest.raises(LimitExceededError):
                access.annotation_views(0)


# --- 6 to 10: when QPDF cannot count ---------------------------------------------------


def test_a_file_qpdf_cannot_open_is_refused_with_the_limit_and_opens_without():
    data, _ = exact()["one form drawn three times"]
    with pytest.raises(LimitUncheckedError) as raised:
        pdfacts.open(b"x" * JUNK_ACCEPTED + data, limits=Limits(max_forms_per_page=10))
    assert raised.value.limit == "max_forms_per_page"
    assert raised.value.reason.reason is UnknownReason.UNREADABLE
    with pdfacts.open(b"x" * JUNK_ACCEPTED + data) as document:
        document.pages[0]


def test_object_streams_that_fail_the_check_are_refused_with_the_limit():
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources << >> /UserUnit 9 0 R >>"
    )
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: page,
        },
        [(9, b"2"), (9, b"3")],
        {9: 0},
        1,
    )
    with pytest.raises(LimitUncheckedError) as raised:
        pdfacts.open(data, limits=Limits(max_forms_per_page=10))
    assert raised.value.reason.reason is UnknownReason.INVALID


def test_a_page_tree_qpdf_changed_leaves_the_page_unchecked():
    kid = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 9 0 R >>"
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R %s] /Count 2 >>" % kid,
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 9 0 R >>",
            9: stream(b""),
        },
        1,
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10)) as document:
        with pytest.raises(LimitUncheckedError) as raised:
            document.pages[0]
    assert raised.value.reason.reason is UnknownReason.UNREADABLE


@pytest.mark.parametrize(
    "content",
    [b"[/Fx Do] /Fx Do", b"<< /A /Fx Do >> /Fx Do"],
    ids=["an operator in an array", "an operator in a dictionary"],
)
def test_content_qpdf_cannot_read_leaves_the_page_unchecked(content):
    data = page_file(content, FX, {10: LINE})
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10)) as document:
        with pytest.raises(LimitUncheckedError) as raised:
            document.pages[0]
    assert raised.value.reason.reason is UnknownReason.UNREADABLE
    with pdfacts.open(data) as document:
        document.pages[0]


@pytest.mark.parametrize(
    "content",
    [b") /Fx Do", b"/Other /Fx Do", b"] /Fx Do", b"(a\\) /Fx Do) /Fx Do"],
    ids=["a stray )", "two names", "a stray ]", "an escaped paren in a string"],
)
def test_the_name_is_taken_next_to_the_operator(content):
    # Fx draws a form; Other is an image. PDFium draws the form once in each case.
    data = page_file(
        content,
        b"<< /XObject << /Fx 10 0 R /Other 11 0 R >> >>",
        {10: LINE, 11: stream(b"\x00", IMAGE)},
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        document.pages[0]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        assert document._qpdf.parsed_streams(0) == 1


def contents_file(contents: bytes) -> bytes:
    """A page whose /Contents is the stream object written as `contents`."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources "
            + FX
            + b" /Contents 5 0 R >>",
            5: contents,
            10: LINE,
        },
        1,
    )


def test_a_filter_qpdf_does_not_know_leaves_the_page_unchecked():
    data = contents_file(b"<< /Length 6 /Filter /NoSuchFilter >>\nstream\n/Fx Do\nendstream")
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10)) as document:
        with pytest.raises(LimitUncheckedError):
            document.pages[0]


def test_content_cut_short_is_counted_as_far_as_it_decodes_and_qpdf_says_so():
    raw = b"/Fx Do " * 50 + b" " * 2000
    packed = zlib.compress(raw)
    cut = packed[: len(packed) // 2]
    data = contents_file(
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(cut) + cut + b"\nendstream"
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=50)) as document:
        document.pages[0]
        assert any("input stream is complete" in warning for warning in document.warnings)
    with pdfacts.open(data, limits=Limits(max_forms_per_page=49)) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.found == 50
    with pdfacts.open(data) as document:
        document.pages[0]
        assert not any("input stream is complete" in warning for warning in document.warnings)


def test_engines_that_count_different_pages_are_refused_with_the_limit(monkeypatch):
    original = QpdfDocument.page_count
    monkeypatch.setattr(QpdfDocument, "page_count", lambda self: original(self) + 1)
    data, _ = exact()["one form drawn three times"]
    with pytest.raises(LimitUncheckedError) as raised:
        pdfacts.open(data, limits=Limits(max_forms_per_page=10))
    assert raised.value.reason.reason is UnknownReason.ENGINES_DISAGREE


def test_content_that_ends_in_a_string_is_counted_as_pdfium_reads_it():
    """pikepdf warns of it; where warnings are errors, the page cannot be counted."""
    data = page_file(b"/Fx Do (abc /Fx Do", FX, {10: LINE})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
            document.pages[0]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
            with pytest.raises(LimitUncheckedError):
                document.pages[0]


def test_the_deadline_is_checked_after_the_count(monkeypatch, clock):
    now = [0.0]
    real = QpdfDocument.parsed_streams

    def slow(self, index):
        now[0] = 6.0
        return real(self, index)

    monkeypatch.setattr(QpdfDocument, "parsed_streams", slow)
    data, _ = exact()["one form drawn three times"]
    clock(lambda: now[0])
    with pdfacts.open(data, limits=Limits(max_forms_per_page=3, deadline_seconds=5)) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.limit == "deadline_seconds"


def lookups() -> dict[str, tuple[bytes, int]]:
    """Where PDFium finds a name. The page names /X as form 31, which draws two
    lines (3); each other /X is a line (1)."""
    x3 = {31: form(b"/Y Do /Y Do", b"<< /XObject << /Y 32 0 R >> >>"), 32: LINE, 33: LINE}
    return {
        "a form whose /Resources lack /XObject finds /X in the page's": (
            page_file(
                b"/A Do",
                b"<< /XObject << /A 20 0 R /X 31 0 R >> >>",
                {**x3, 20: form(b"/X Do", b"<< /Font << >> >>")},
            ),
            1 + 3,
        ),
        "an appearance whose /Resources lack /XObject finds /X in the page's": (
            page_file(
                b"",
                b"<< /XObject << /X 31 0 R >> >>",
                {**x3, 20: form(b"/X Do", b"<< /Font << >> >>"), 60: SQUARE_20},
                annots=b"[60 0 R]",
            ),
            1 + 3,
        ),
        "a soft mask group without /Resources uses the page's, not the form's": (
            page_file(
                b"/A Do",
                b"<< /XObject << /A 20 0 R /X 31 0 R >> >>",
                {
                    **x3,
                    20: form(
                        b"/G1 gs 0 0 10 10 re f",
                        b"<< /XObject << /X 33 0 R >> /ExtGState << /G1 << /SMask << /S"
                        b" /Luminosity /G 64 0 R >> >> >> >>",
                    ),
                    64: form(b"/X Do", b"", GROUP_ENTRIES),
                },
            ),
            1 + (1 + 3),
        ),
        "a tiling pattern without /Resources finds nothing": (
            page_file(
                b"/Pattern cs /P1 scn 0 0 10 10 re f",
                b"<< /XObject << /X 31 0 R >> /Pattern << /P1 61 0 R >> >>",
                {**x3, 61: stream(b"/X Do", PATTERN_BARE)},
            ),
            1,
        ),
    }


SQUARE_20 = b"<< /Type /Annot /Subtype /Square /Rect [0 0 100 100] /AP << /N 20 0 R >> >>"
GROUP_ENTRIES = b" /Group << /S /Transparency /CS /DeviceGray >>"
PATTERN_BARE = (
    b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 100 100]"
    b" /XStep 100 /YStep 100"
)
DIRECT_TYPE3 = (
    b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 100 100] /FontMatrix [0.01 0 0 0.01 0 0]"
    b" /CharProcs << /a 62 0 R >> /Encoding << /Differences [97 /a] >> /FirstChar 97"
    b" /LastChar 97 /Widths [100] /Resources << /XObject << /X %s 0 R >> >> >>"
)


@pytest.mark.parametrize("name", list(lookups()))
def test_names_are_looked_up_as_pdfium_looks_them_up(name):
    data, count = lookups()[name]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=count)) as document:
        document.pages[0]
    if count > 1:
        with pdfacts.open(data, limits=Limits(max_forms_per_page=count - 1)) as document:
            with pytest.raises(LimitExceededError) as raised:
                document.pages[0]
        assert raised.value.found == count


# --- 11: the count follows PDFium's lenient reading, and says what it cannot count ----
#
# Six constructions made the G1 counter read nothing where PDFium parsed an
# expanding chain (measured 2026-10-01): a string /Subtype, a stream where
# PDFium reads a dictionary, a name that breaks QPDF's parser, an integer
# beyond 64 bits, a wrong /Length, and object-stream entries whose bodies are
# stream objects. The counter now reads as PDFium reads, and a page whose
# objects the two engines read differently is refused with LimitUncheckedError.


def counted(data: bytes, count: int) -> None:
    """The count is `count`: it opens at the count and refuses one below it."""
    with pdfacts.open(data, limits=Limits(max_forms_per_page=count)) as document:
        document.pages[0]
    with pdfacts.open(data, limits=Limits(max_forms_per_page=count - 1)) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.found == count


def unchecked(data: bytes) -> None:
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10)) as document:
        with pytest.raises(LimitUncheckedError) as raised:
            document.pages[0]
    assert raised.value.reason.reason is UnknownReason.UNREADABLE


def test_a_form_whose_subtype_is_a_string_counts():
    data = page_file(
        b"/Fx Do /Fx Do",
        b"<< /XObject << /Fx 10 0 R /Fx2 11 0 R >> >>",
        {
            10: stream(b"/Fx2 Do /Fx2 Do", b"/Type /XObject /Subtype (Form) /BBox [0 0 9 9]"),
            **chain(11, 5, twice=True),
        },
    )
    counted(data, 2 * (1 + 2 * (2**5 - 1)))


def test_a_form_s_resources_as_a_stream_are_read_as_a_dictionary():
    data = page_file(
        b"/Fx Do",
        b"<< /XObject << /Fx 10 0 R >> >>",
        {
            10: stream(
                b"/Fx Do /Fx Do", b"/Type /XObject /Subtype /Form /BBox [0 0 9 9] /Resources 30 0 R"
            ),
            30: stream(b"", b"/XObject << /Fx 11 0 R >>"),
            **chain(11, 5, twice=True),
        },
    )
    counted(data, 1 + 2 * (2**5 - 1))


def test_an_xobject_group_as_a_stream_is_read_as_a_dictionary():
    data = page_file(
        b"/Fx Do",
        b"<< /XObject 31 0 R >>",
        {31: stream(b"", b"/Fx 10 0 R"), **chain(10, 6, twice=True)},
    )
    counted(data, 2**6 - 1)


def test_the_page_s_resources_as_a_stream_are_read_as_a_dictionary():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 5 0 R"
            b" /Resources 31 0 R >>",
            5: stream(b"/Fx Do"),
            31: stream(b"", b"/XObject << /Fx 10 0 R >>"),
            **chain(10, 6, twice=True),
        },
        1,
    )
    counted(data, 2**6 - 1)


def test_a_name_that_breaks_qpdf_s_parser_leaves_the_page_unchecked():
    unchecked(
        page_file(b"/Fx#00 Do", b"<< /XObject << /Fx#00 10 0 R >> >>", chain(10, 6, twice=True))
    )


def test_an_integer_beyond_64_bits_leaves_the_page_unchecked():
    unchecked(
        page_file(
            b"/Fx Do",
            b"<< /XObject << /Fx 10 0 R >> >>",
            {
                10: stream(
                    b"/Fx Do /Fx Do",
                    b"/Type /XObject /Subtype /Form /BBox [0 0 9 9]"
                    b" /Big 99999999999999999999999999999999999"
                    b" /Resources << /XObject << /Fx 11 0 R >> >>",
                ),
                **chain(11, 5, twice=True),
            },
        )
    )


def test_a_wrong_length_on_the_content_leaves_the_page_unchecked():
    unchecked(
        build(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
                4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 5 0 R"
                b" /Resources << /XObject << /Fx 10 0 R >> >> >>",
                5: b"<< /Length 2 >>\nstream\n0 0\nstream\n/Fx Do /Fx Do\nendstream",
                **chain(10, 6, twice=True),
            },
            1,
        )
    )


def _object_stream_chain(
    page_content: bytes,
    page_resources: bytes,
    extra: dict[int, bytes],
    first_entries: bytes,
    n: int,
    *,
    annots: bytes = b"",
) -> bytes:
    """A file whose xref says objects 10..10+n-1 are compressed in an object
    stream whose entries hold what look like stream-object bodies; PDFium
    parses them as streams (measured, 2026-10-01), QPDF reads dictionaries."""
    bodies = b""
    heads = []
    for i in range(n):
        heads.append((10 + i, len(bodies)))
        if i == n - 1:
            line = b"0 0 m 1 1 l S\n"
            bodies += (
                b"<< /Length %d /Type /XObject /Subtype /Form /BBox [0 0 9 9] >>\nstream\n%s"
                b" endstream\n" % (len(line), line)
            )
        else:
            content = b"/Fx Do /Fx Do\n"
            entries = (
                first_entries
                if i == 0
                else b"/Type /XObject /Subtype /Form /BBox [0 0 9 9]"
                b" /Resources << /XObject << /Fx %d 0 R >> >>" % (11 + i)
            )
            bodies += b"<< /Length %d %s >>\nstream\n%s endstream\n" % (
                len(content),
                entries,
                content,
            )
    head = b" ".join(b"%d %d" % (number, offset) for number, offset in heads) + b" "
    data = head + bodies
    out = bytearray(b"%PDF-1.7\n")
    where = {}
    physical = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        3: stream(page_content),
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 3 0 R /Resources "
        + page_resources
        + (b" /Annots " + annots + b" " if annots else b"")
        + b" >>",
        **extra,
    }
    for number in sorted(physical):
        where[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, physical[number])
    where[8] = len(out)
    out += (
        b"8 0 obj\n<< /Type /ObjStm /N %d /First %d /Length %d >>\nstream\n%sendstream\nendobj\n"
        % (len(heads), len(head), len(data), data)
    )
    import struct as _struct

    size = max([*where, 9, *range(10, 10 + n)]) + 1
    at = len(out)
    rows = b""
    for number in range(size):
        if number in where:
            rows += _struct.pack(">BIH", 1, where[number], 0)
        elif number == 9:
            rows += _struct.pack(">BIH", 1, at, 0)
        elif 10 <= number < 10 + n:
            rows += _struct.pack(">BIH", 2, 8, number - 10)
        else:
            rows += _struct.pack(">BIH", 0, 0, 65535 if number == 0 else 0)
    out += b"9 0 obj\n<< /Type /XRef /Size %d /W [1 4 2] /Root 1 0 R /Length %d >>\nstream\n" % (
        size,
        len(rows),
    )
    out += rows + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % at
    return bytes(out)


OBJSTM_FORM = (
    b"/Type /XObject /Subtype /Form /BBox [0 0 9 9] /Resources << /XObject << /Fx 11 0 R >> >>"
)


def test_a_form_chain_in_an_object_stream_leaves_the_page_unchecked():
    unchecked(
        _object_stream_chain(
            b"/Fx Do /Fx Do\n", b"<< /XObject << /Fx 10 0 R >> >>", {}, OBJSTM_FORM, 6
        )
    )


def test_a_pattern_chain_in_an_object_stream_leaves_the_page_unchecked():
    unchecked(
        _object_stream_chain(
            b"/Pattern cs /P1 scn 0 0 9 9 re f\n",
            b"<< /Pattern << /P1 10 0 R >> >>",
            {},
            b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 9 9]"
            b" /XStep 9 /YStep 9 /Resources << /XObject << /Fx 11 0 R >> >>",
            6,
        )
    )


def test_an_appearance_written_into_an_object_stream_leaves_the_page_unchecked():
    unchecked(
        _object_stream_chain(
            b"",
            b"<< >>",
            {60: b"<< /Type /Annot /Subtype /Square /Rect [0 0 100 100] /AP << /N 10 0 R >> >>"},
            b"/Type /XObject /Subtype /Form /BBox [0 0 9 9]",
            1,
            annots=b"[60 0 R]",
        )
    )


def test_an_ap_written_as_a_stream_is_read_by_its_dictionary():
    # Measured: PDFium takes the stream's dictionary at /AP and parses the
    # appearance it names (2026-10-01; the review of #62 measured the same).
    data = page_file(
        b"",
        b"<< >>",
        {
            10: form(b"/Fx Do", b"<< /XObject << /Fx 11 0 R >> >>"),
            11: LINE,
            60: b"<< /Type /Annot /Subtype /Square /Rect [0 0 100 100] /AP 33 0 R >>",
            33: stream(b"", b"/N 10 0 R"),
        },
        annots=b"[60 0 R]",
    )
    counted(data, 2)


# --- 12: what PDFium parses once is counted once, in any drawing order (#266) ----------
#
# Measured with PDFium 161.0.8216.0 (#266): a Type 3 glyph PDFium shows is
# parsed once for the page, with the names of the first place it is shown,
# however often and wherever it is shown. Forms A (20) and B (21) both use the
# item, with the page's resources; each case is drawn in every order. A Type 3
# font counts once, each code as its largest glyph.

EMPTY_GLYPH = stream(b"100 0 0 0 100 100 d1")
SHOWS_A = form(b"BT /T3 12 Tf (a) Tj ET")


def once_cases() -> dict[str, tuple[bytes, bytes, dict[int, bytes], int]]:
    """Name: the forms' content, the page's resources, the objects, and the
    streams the item makes PDFium parse, counted once."""
    xobjects = b"/XObject << /A 20 0 R /B 21 0 R >>"
    fonts = b"<< " + xobjects + b" /Font << /T3 63 0 R >> >>"
    return {
        "a Type 3 font without /Resources": (
            SHOWS_A,
            fonts,
            {62: EMPTY_GLYPH, 66: EMPTY_GLYPH, 63: TYPE3 % b""},
            ALL_CODES * 1,
        ),
        "a Type 3 font with empty /Resources": (
            SHOWS_A,
            fonts,
            {62: EMPTY_GLYPH, 66: EMPTY_GLYPH, 63: TYPE3 % b"/Resources << >> "},
            ALL_CODES * 1,
        ),
        "a tiling pattern whose cell draws a form": (
            form(b"/Pattern cs /P1 scn 0 0 10 10 re f"),
            b"<< " + xobjects + b" /Pattern << /P1 61 0 R >> >>",
            {10: LINE, 61: stream(b"/Fx Do", PATTERN)},
            1 + 1,
        ),
        "a soft mask group that draws a form": (
            form(b"/G1 gs 0 0 10 10 re f"),
            b"<< "
            + xobjects
            + b" /ExtGState << /G1 << /SMask << /S /Luminosity /G 64 0 R >> >> >> >>",
            {10: LINE, 64: stream(b"/Fx Do", GROUP)},
            1 + 1,
        ),
    }


DRAWINGS = sorted(
    {*itertools.permutations((b"/A", b"/A", b"/B")), *itertools.permutations((b"/A", b"/B"))}
    | {(b"/A", b"/A", b"/A")}
)


@pytest.mark.parametrize("drawing", DRAWINGS, ids=lambda d: b" ".join(d).decode())
@pytest.mark.parametrize("name", list(once_cases()))
def test_what_is_parsed_once_counts_the_same_in_every_drawing_order(name, drawing):
    content, resources, objects, once = once_cases()[name]
    data = page_file(
        b" ".join(d + b" Do" for d in drawing), resources, {20: content, 21: content, **objects}
    )
    # One for each form drawn, and the item's streams once.
    counted(data, len(drawing) + once)


# A Type 3 font counts for being reachable, not for being selected (#266):
# PDFium takes a font's name from operands and keys QPDF can read otherwise, so
# every Type 3 font in a /Font the page's streams use, and every one the array
# of an /ExtGState there refers to under a key PDFium takes as /Font, its first
# four bytes "Font", counts once for the page: each code, 256, and
# one parse more, as its largest glyph. A glyph whose bytes hold Tf, gs, Do,
# sh, scn or SCN may make PDFium parse another stream, and the page is refused
# (read in PDFium's source, chromium/8216, and measured with PDFium 161.0.8216.0).


def type3_font(
    encoding: bytes = b"<< /Differences [97 /a /b] >>",
    *,
    box: bytes = b"/FontBBox [0 0 100 100]",
    resources: bytes = TYPE3_RESOURCES,
) -> bytes:
    return (
        b"<< /Type /Font /Subtype /Type3 " + box + b" /FontMatrix [0.01 0 0 0.01 0 0]"
        b" /CharProcs << /a 62 0 R /b 66 0 R >> /Encoding " + encoding + b" /FirstChar 0"
        b" /LastChar 255 /Widths [" + b"100 " * 256 + b"] " + resources + b">>"
    )


TRUETYPE = b"<< /Type /Font /Subtype /TrueType /BaseFont /Arial >>"
GLYPH = stream(b"100 0 0 0 100 100 d1 0 0 100 100 re f")


def spellings() -> dict[str, tuple[bytes, bytes, bytes]]:
    """Name: what the page writes before it shows ab, its /Font key, and its
    /ExtGState: each selects the Type 3 font by a spelling or an operand QPDF
    reads otherwise than PDFium, which parses both glyphs (the review of #266,
    measured with PDFium 161.0.8216.0)."""
    return {
        # PDFium keeps 255 bytes of a name after its slash: 85 S of the 86.
        "a gs name PDFium cuts short": (
            b"/" + b"S" * 85 + b" gs",
            b"T3",
            b"/" + b"#53" * 85 + b"X << /Font [/T3 12] >>",
        ),
        # PDFium takes a boolean as the name true or false.
        "a boolean Tf": (b"true 12 Tf", b"true", b""),
        "a boolean gs": (b"false gs", b"T3", b"/false << /Font [/T3 12] >>"),
    }


def spelled(content: bytes, key: bytes, states: bytes, font: bytes) -> bytes:
    return page_file(
        b"BT " + content + b" 10 10 Td (ab) Tj ET",
        b"<< /Font << /" + key + b" 63 0 R >> /ExtGState << " + states + b" >> >>",
        {62: GLYPH, 66: GLYPH, 63: font},
    )


@pytest.mark.parametrize("name", list(spellings()))
def test_a_type3_font_counts_however_the_page_selects_it(name):
    """Each code as the largest glyph, 1, whatever selects the font; PDFium
    parses the two glyphs. With a TrueType font in its place the page counts
    nothing, as before."""
    content, key, states = spellings()[name]
    counted(spelled(content, key, states, type3_font()), ALL_CODES * 1)
    with pdfacts.open(
        spelled(content, key, states, TRUETYPE), limits=Limits(max_forms_per_page=1)
    ) as document:
        document.pages[0]
        assert document._qpdf.parsed_streams(0) == 0


def reachable() -> dict[str, tuple[bytes, bytes, dict[int, bytes], int]]:
    """Name: the page's content and resources, the objects, and the count."""
    glyphs = {62: GLYPH, 66: GLYPH, 63: type3_font(resources=b"")}
    return {
        "in the page's /Font, never selected": (
            b"",
            b"<< /Font << /T3 63 0 R >> >>",
            glyphs,
            ALL_CODES,
        ),
        "only in an array of an /ExtGState no gs names, under a key taken as /Font": (
            b"",
            b"<< /ExtGState << /Z << /FontWhatever [63 0 R 12] >> >> >>",
            glyphs,
            ALL_CODES,
        ),
        "in a form's own /Font, the form drawn twice": (
            b"/F Do /F Do",
            b"<< /XObject << /F 20 0 R >> >>",
            {**glyphs, 20: form(b"", b"<< /Font << /T3 63 0 R >> >>")},
            2 + ALL_CODES,
        ),
        "in the page's /Font, a form's and an /ExtGState: once": (
            b"/F Do",
            b"<< /XObject << /F 20 0 R >> /Font << /A 63 0 R >>"
            b" /ExtGState << /S << /Font [63 0 R 12] >> >> >>",
            {**glyphs, 20: form(b"", b"<< /Font << /B 63 0 R >> >>")},
            1 + ALL_CODES,
        ),
        "a TrueType font: only the forms drawn": (
            b"BT /TT 12 Tf (ab) Tj ET /Fx Do /Fx Do",
            b"<< /Font << /TT 64 0 R >> /XObject << /Fx 10 0 R >> >>",
            {64: TRUETYPE, 10: LINE},
            2,
        ),
    }


@pytest.mark.parametrize("name", list(reachable()))
def test_a_type3_font_counts_where_the_page_can_reach_it(name):
    content, resources, objects, count = reachable()[name]
    counted(page_file(content, resources, objects), count)


def test_a_damaged_font_the_page_does_not_use_leaves_it_unchecked():
    """QPDF mis-reads /Other, which the page never selects: every font is
    resolved, to tell a Type 3 one, which can only refuse more (the review of
    #266)."""
    data = page_file(
        b"BT /TT 12 Tf (ab) Tj ET",
        b"<< /Font << /TT 63 0 R /Other 64 0 R >> >>",
        {63: TRUETYPE, 64: b"]"},
    )
    unchecked(data)


@pytest.mark.parametrize("before", [True, False], ids=["selected before", "selected after"])
def test_a_type3_font_counts_the_same_wherever_the_page_selects_it(before):
    """Form F shows b without a Tf; the page selects the font before drawing F,
    or after: the font counts the same."""
    select = b"BT /T3 12 Tf ET"
    content = select + b" /F Do" if before else b"/F Do " + select
    data = page_file(
        content,
        b"<< /Font << /T3 63 0 R >> /XObject << /F 20 0 R >> >>",
        {20: form(b"BT (b) Tj ET"), 63: type3_font(resources=b""), 62: GLYPH, 66: GLYPH},
    )
    counted(data, 1 + ALL_CODES)


# --- What leaves the page unchecked: a glyph that may parse more, 0x80 and 0xFF ----
#
# The review of #266, round 6. Measured with PDFium 161.0.8216.0.

SHOWS_AB = b"BT /T3 12 Tf 10 10 Td (ab) Tj ET"
# What a glyph procedure may hold that makes PDFium parse another stream, as an
# operator and in a comment.
PARSES_MORE = {
    "Do": b"/Fx Do",
    "gs": b"/G1 gs",
    "Tf": b"BT /T3 12 Tf (b) Tj ET",
    "sh": b"/S1 sh",
    "scn": b"/Pattern cs /P1 scn 0 0 10 10 re f",
    "SCN": b"/Pattern CS /P1 SCN 0 0 10 10 re S",
}


def parses_more() -> dict[str, bytes]:
    """Pages that can reach a Type 3 font one of whose glyph procedures holds
    Tf, gs, Do, sh, scn or SCN in its bytes."""
    cases = {}
    for operator, written in PARSES_MORE.items():
        for where, glyph in (
            ("as an operator", written),
            ("in a comment", b"% " + operator.encode()),
        ):
            cases[f"{operator} {where}"] = page_file(
                SHOWS_AB,
                b"<< /Font << /T3 63 0 R >> >>",
                {
                    10: LINE,
                    62: stream(b"100 0 0 0 100 100 d1 " + glyph),
                    66: GLYPH,
                    63: type3_font(),
                },
            )
    # The review's case: the font has no /Resources, so the glyph draws /Fx
    # with the resources of form F, where /Fx heads 33 × 33 forms; the page's
    # own resources hold no /Fx. Counted 1029 before, PDFium drew 1089 leaves.
    cases["a font without /Resources, its glyph drawing in a form's resources"] = page_file(
        b"/F Do",
        b"<< /Font << /T3 63 0 R >> /XObject << /F 20 0 R >> >>",
        {
            20: form(SHOWS_AB.replace(b"12 Tf", b"100 Tf"), b"<< /XObject << /Fx 10 0 R >> >>"),
            62: stream(b"100 0 0 0 100 100 d1 " + b"/Fx Do 1 0 0 1 0 2 cm " * 33),
            66: EMPTY_GLYPH,
            63: type3_font(resources=b""),
            10: form(b"/X Do 1 0 0 1 2 0 cm " * 33, b"<< /XObject << /X 11 0 R >> >>"),
            11: form(b"0 0 1 1 re f"),
        },
    )
    cases["a font reached only in an /ExtGState, its glyph drawing a chain"] = page_file(
        b"",
        b"<< /ExtGState << /Z << /Font [63 0 R 12] >> >> >>",
        {
            62: stream(b"100 0 0 0 100 100 d1 /Fx Do"),
            66: GLYPH,
            63: type3_font(),
            **chain(10, 18, True),
        },
    )
    return cases


@pytest.mark.parametrize("name", list(parses_more()))
def test_a_type3_glyph_that_may_parse_another_stream_leaves_the_page_unchecked(monkeypatch, name):
    """PDFium may parse another stream for each code, at each of four levels
    of glyphs (kMaxType3FormLevel), with the names of whichever stream selects
    the font: refused before PDFium loads the page."""

    def must_not_run(*args, **kwargs):
        raise AssertionError("PDFium loaded the page")

    monkeypatch.setattr(pdfium.PdfiumDocument, "_read_page", must_not_run)
    unchecked(parses_more()[name])


def white() -> dict[str, tuple[bytes, bytes, dict[int, bytes], int]]:
    """Name: the page's content and resources, the objects, and the count: a
    stream holds 0x80 or 0xFF, which PDFium reads as white space and QPDF as
    part of a token, and the count as a space, as PDFium does."""
    glyphs = {62: GLYPH, 66: GLYPH, 63: type3_font(resources=b"")}
    pattern = stream(
        SHOWS_AB, PATTERN.split(b" /Resources")[0] + b" /Resources << /Font << /T3 63 0 R >> >>"
    )
    image = b"BI /W 2 /H 1 /CS /G /BPC 8 ID \x80\xff EI "
    return {
        "0x80 after Tf": (
            b"BT /T3 12 Tf\x80 10 10 Td (ab) Tj ET",
            b"<< /Font << /T3 63 0 R >> >>",
            glyphs,
            ALL_CODES,
        ),
        "0x80 between the name and the size": (
            b"BT /T3\x8012 Tf 10 10 Td (ab) Tj ET",
            b"<< /Font << /T3 63 0 R >> >>",
            glyphs,
            ALL_CODES,
        ),
        "0xFF after gs": (
            b"/S gs\xff BT 10 10 Td (ab) Tj ET",
            b"<< /ExtGState << /S << /Font [63 0 R 12] >> >> >>",
            glyphs,
            ALL_CODES,
        ),
        # The review's case: QPDF reads the operator scn\x80 and counted 0;
        # PDFium paints the pattern, whose cell shows both glyphs (864 dark
        # bytes, as without the 0x80).
        "0x80 after scn": (
            b"/Pattern cs /P1 scn\x80 0 0 100 100 re f",
            b"<< /Pattern << /P1 61 0 R >> >>",
            {**glyphs, 61: pattern},
            1 + ALL_CODES,
        ),
        # PDFium draws the form, 7500 dark bytes of a filled form as for /Fx Do.
        "0xFF after the name of Do, 0x80 before Do": (
            b"/Fx\xff Do /Fx\x80Do",
            FX,
            {10: LINE},
            2,
        ),
        "0x80 in a string": (b"BT (a\x80) Tj ET", FX, {10: LINE}, 0),
        "0x80 and 0xFF in an inline image, a form drawn after it": (
            image + b"/Fx Do /Fx Do",
            FX,
            {10: LINE},
            2,
        ),
        "0xFF in a form's content, after Do": (
            b"/F Do /F Do",
            b"<< /XObject << /F 20 0 R /Fx 10 0 R >> >>",
            {20: form(b"/Fx Do\xff"), 10: LINE},
            2 * (1 + 1),
        ),
        "0xFF in an appearance, after Do": (
            b"",
            FX,
            {60: SQUARE_20, 20: form(b"/Fx Do\xff", FX), 10: LINE},
            1 + 1,
        ),
    }


@pytest.mark.parametrize("name", list(white()))
def test_0x80_and_0xff_are_read_as_white_space_as_pdfium_reads_them(name):
    content, resources, objects, count = white()[name]
    annots = b"[60 0 R]" if 60 in objects else b""
    data = page_file(content, resources, objects, annots=annots)
    if count > 1:
        counted(data, count)
    else:
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
            document.pages[0]
            assert document._qpdf.parsed_streams(0) == count


def test_0x80_after_scn_counts_without_it():
    """The review's pattern, without the 0x80: the cell once, and the font
    whose glyphs it shows."""
    pattern = stream(
        SHOWS_AB, PATTERN.split(b" /Resources")[0] + b" /Resources << /Font << /T3 63 0 R >> >>"
    )
    data = page_file(
        b"/Pattern cs /P1 scn 0 0 100 100 re f",
        b"<< /Pattern << /P1 61 0 R >> >>",
        {62: GLYPH, 66: GLYPH, 63: type3_font(resources=b""), 61: pattern},
    )
    counted(data, 1 + ALL_CODES)


@pytest.mark.parametrize(
    "resources, objects",
    [
        (b"<< /Font << /TT 64 0 R >> >>", {64: TRUETYPE}),
        (b"<< /XObject << /Im 11 0 R >> >>", {11: stream(b"\x00", IMAGE)}),
        (b"<< >>", {}),
    ],
    ids=["a TrueType font", "an image", "nothing"],
)
def test_0x80_and_0xff_where_nothing_counted_is_reachable_count_as_before(resources, objects):
    data = page_file(b"BT /TT 12 Tf\x80 (a\xff) Tj ET /Im\xff Do", resources, objects)
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        document.pages[0]
        assert document._qpdf.parsed_streams(0) == 0


def test_0x80_in_a_glyph_counts_as_before():
    """A glyph is read with no resources (_ALONE): it holds none of the
    operators that make PDFium parse more, so a 0x80 there hides none, even
    where its font's own resources hold a form."""
    data = page_file(
        SHOWS_AB,
        b"<< /Font << /T3 63 0 R >> >>",
        {
            62: stream(b"100 0 0 0 100 100 d1 0 0 1 1 re f % \x80"),
            66: GLYPH,
            63: type3_font(),
            10: LINE,
        },
    )
    counted(data, ALL_CODES)


def records(monkeypatch) -> list:
    """Each Type 3 font a count takes, from here on; a count that takes more
    than 50 stops, which leaves the page uncountable."""
    made: list = []
    real = qpdf_backend._Type3Font.__init__

    def record(self, font):
        made.append(font)
        if len(made) > 50:
            raise RuntimeError("more than 50 records of Type 3 fonts")
        real(self, font)

    monkeypatch.setattr(qpdf_backend._Type3Font, "__init__", record)
    return made


def test_a_font_written_in_place_counts_once_in_a_cycle_of_resources(monkeypatch):
    """The review's case: object 91 holds font A written in place, whose
    /Resources are 91 again. A is one font, known by 91 and its path there."""
    font = type3_font(resources=b"/Resources 91 0 R")
    data = page_file(
        b"q Q", b"91 0 R", {91: b"<< /Font << /A " + font + b" >> >>", 62: GLYPH, 66: GLYPH}
    )
    made = records(monkeypatch)
    with pdfacts.open(data) as document:
        assert document._qpdf.parsed_streams(0) == ALL_CODES
    assert len(made) == 1


def in_place() -> dict[str, tuple[bytes, bytes, dict[int, bytes], int, int]]:
    """Name: the page's content and resources, the objects, the count, and the
    Type 3 fonts it takes."""
    font = type3_font(resources=b"")
    return {
        "two fonts written in place, sharing glyphs: each counts": (
            b"",
            b"<< /Font << /A " + font + b" /B " + font + b" >> >>",
            {62: GLYPH, 66: GLYPH},
            2 * ALL_CODES,
            2,
        ),
        "a font in place in resources the page and a form share: once": (
            b"/F Do",
            b"91 0 R",
            {
                91: b"<< /Font << /A " + font + b" >> /XObject << /F 20 0 R >> >>",
                20: form(b"", b"91 0 R"),
                62: GLYPH,
                66: GLYPH,
            },
            1 + ALL_CODES,
            1,
        ),
        "a font in place in a form's own resources, the form drawn twice: once": (
            b"/F Do /F Do",
            b"<< /XObject << /F 20 0 R >> >>",
            {20: form(b"", b"<< /Font << /A " + font + b" >> >>"), 62: GLYPH, 66: GLYPH},
            2 + ALL_CODES,
            1,
        ),
        "a font in place in an array of an /ExtGState: once": (
            b"",
            b"<< /ExtGState << /S << /Font [" + font + b" 12] >> >> >>",
            {62: GLYPH, 66: GLYPH},
            ALL_CODES,
            1,
        ),
    }


@pytest.mark.parametrize("name", list(in_place()))
def test_a_font_written_in_place_is_known_by_the_object_that_holds_it(monkeypatch, name):
    content, resources, objects, count, fonts = in_place()[name]
    data = page_file(content, resources, objects)
    made = records(monkeypatch)
    with pdfacts.open(data) as document:
        assert document._qpdf.parsed_streams(0) == count
    assert len(made) == fonts
    counted(data, count)


@pytest.mark.parametrize(
    "font, count",
    [(TRUETYPE, 0), (type3_font(resources=b""), ALL_CODES)],
    ids=["TrueType", "Type 3"],
)
def test_a_font_key_that_is_no_utf8(font, count):
    """A review's case: a key that is no UTF-8, which pikepdf gives with
    surrogate escapes; /#FE, since 0xFF is refused (the review of #266). A
    TrueType font under it counts 0, at a limit of 1."""
    data = page_file(b"q Q", b"<< /Font << /#FE 63 0 R >> >>", {63: font, 62: GLYPH, 66: GLYPH})
    with pdfacts.open(data, limits=Limits(max_forms_per_page=max(count, 1))) as document:
        document.pages[0]
        assert document._qpdf.parsed_streams(0) == count


def recording(monkeypatch) -> list:
    """Each _ParsedStreams that counts a page, from here on."""
    made: list = []
    real = qpdf_backend._ParsedStreams.page

    def page(self, page, written):
        made.append(self)
        return real(self, page, written)

    monkeypatch.setattr(qpdf_backend._ParsedStreams, "page", page)
    return made


def test_nothing_waits_to_be_counted_after_a_page_that_cannot_be_counted(monkeypatch):
    """The page sets a soft mask, waiting to be counted, then draws a form in a
    filter QPDF does not know."""
    made = recording(monkeypatch)
    data = page_file(
        b"/G1 gs /Fx Do",
        SOFT_MASK[:-2] + b" /XObject << /Fx 10 0 R >> >>",
        {64: stream(b"", GROUP), 10: form(b"", extra=b" /Filter /Bogus")},
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        with pytest.raises(LimitUncheckedError):
            document.pages[0]
    assert [counter._pending for counter in made] == [[]]


def test_nothing_waits_to_be_counted_after_an_interrupt(monkeypatch):
    """A pattern and a soft mask wait to be counted; an interrupt comes while
    the mask group, the last one queued, is counted."""
    made = recording(monkeypatch)
    real = qpdf_backend._ParsedStreams._stream

    def interrupted(self, stream_, context, depth):
        if stream_.objgen == (64, 0):
            raise KeyboardInterrupt
        return real(self, stream_, context, depth)

    monkeypatch.setattr(qpdf_backend._ParsedStreams, "_stream", interrupted)
    data = page_file(
        b"/Pattern cs /P1 scn 0 0 10 10 re f /G1 gs",
        SOFT_MASK[:-2] + b" /Pattern << /P1 61 0 R >> >>",
        {10: LINE, 61: stream(b"/Fx Do", PATTERN), 64: stream(b"/Fx Do", GROUP)},
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=10)) as document:
        with pytest.raises(KeyboardInterrupt):
            document.pages[0]
    assert [counter._pending for counter in made] == [[]]


# Bytes outside the tokens of content (the review of #266, round 8): where an
# inline image ends, and the names of the dictionaries the count reads.
DRAW_TWICE = b"/Fx Do 1 0 0 1 60 0 cm /Fx Do"
BOX = {10: form(b"0 0 50 50 re f")}


@pytest.mark.parametrize(
    "samples",
    [b"x EI\xff% ", b"x EI % "],
    ids=["0xFF after the EI inside", "a space after the EI inside"],
)
def test_an_inline_image_qpdf_ends_early_leaves_the_page_unchecked(samples):
    """The review's case: six gray samples of 8 bits, x EI and two more bytes,
    then the image's EI. PDFium takes six bytes (ReadInlineStream) and then
    draws both forms, 5000 dark bytes; QPDF ends the image at the EI inside,
    where the % that follows hides both Do."""
    content = b"BI /W 6 /H 1 /CS /G /BPC 8 ID " + samples + b"EI " + DRAW_TWICE
    unchecked(page_file(content, FX, BOX))


@pytest.mark.parametrize(
    "header, samples",
    [
        (b"/W 6 /H 1 /CS /G /BPC 8", b"abcdef"),
        (b"/Width 2 /Height 1 /ColorSpace /DeviceRGB /BitsPerComponent 8", b"abcdef"),
        (b"/W 9 /H 2", b"abcd"),
    ],
    ids=["gray", "RGB, keys in full", "1 bit with no colour space"],
)
def test_an_unfiltered_inline_image_qpdf_ends_where_pdfium_does_is_counted(header, samples):
    """The data QPDF takes is the size PDFium takes, then white space."""
    content = b"BI " + header + b" ID " + samples + b"\nEI " + DRAW_TWICE
    counted(page_file(content, FX, BOX), 2)


@pytest.mark.parametrize(
    "header, samples, refused",
    [
        (b"/W 1 /H 1 /F /AHx", b"6EI1>", True),
        (b"/W 1 /H 1 /F /AHx", b"61>", False),
        (b"/W 1 /H 1 /CS /Cs1 /BPC 8", b"a EI", True),
        (b"/W 1 /H 1 /CS /Cs1 /BPC 8", b"a", False),
        # PDFium sizes this one 3 bytes (no /Cs1 among the resources: 3
        # components), aEI: QPDF ends it at the first EI, after a.
        (b"/W 1 /H 1 /CS /Cs1 /BPC 8", b"aEI", True),
    ],
    ids=[
        "filtered, EI inside",
        "filtered",
        "colour space by name, EI inside",
        "by name",
        "EI after QPDF's end",
    ],
)
def test_an_inline_image_pdfium_may_size_otherwise_holds_no_ei(header, samples, refused):
    """A filtered image, or one whose colour space is not sized here: PDFium
    decodes it or sizes it to find its end, so QPDF's data must not hold EI,
    nor the rest of the stream an EI that ends no image for QPDF."""
    content = b"BI " + header + b" ID " + samples + b" EI " + DRAW_TWICE
    data = page_file(content, FX, BOX)
    if refused:
        unchecked(data)
    else:
        counted(data, 2)


def test_an_inline_image_qpdf_finds_no_end_of_leaves_the_page_unchecked():
    """QPDF reads to the end of the stream for the image's data and warns of
    it in the scratch document; PDFium may end it earlier."""
    unchecked(page_file(DRAW_TWICE + b" BI /W 0 /H 1 ID EI " + DRAW_TWICE, FX, BOX))


def test_an_inline_image_of_uncertain_end_where_nothing_is_counted_counts():
    """The refusal holds only where something counted is reachable."""
    content = b"BI /W 6 /H 1 /CS /G /BPC 8 ID x EI % EI " + DRAW_TWICE
    data = page_file(content, b"<< >>")
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        document.pages[0]
        assert document._qpdf.parsed_streams(0) == 0


def test_a_resource_key_and_operand_both_ending_in_0xff_leave_the_page_unchecked():
    """The review's case: /Fx\xff in the content and as the key. PDFium reads
    /Fx in both and draws the form twice, 5000 dark bytes; QPDF's key keeps
    the byte, so the count found no form."""
    unchecked(page_file(DRAW_TWICE.replace(b"Fx", b"Fx\xff"), FX.replace(b"Fx", b"Fx\xff"), BOX))


@pytest.mark.parametrize("key", [b"/Type3", b"/CharProcs"])
def test_a_type_3_font_whose_name_ends_in_0xff_leaves_the_page_unchecked(key):
    """The review's case: /Subtype /Type3\xff, or the key /CharProcs\xff.
    PDFium reads the font and its glyph a, which draws two forms (288 dark
    bytes); QPDF sees no Type 3 font, or no procedures."""
    glyph = stream(b"100 0 0 0 100 100 d1 /Fx Do /Fx Do")
    data = page_file(
        b"BT /T3 12 Tf 10 10 Td (ab) Tj ET",
        b"<< /Font << /T3 63 0 R >> >>",
        {
            63: type3_font().replace(key, key + b"\xff"),
            62: glyph,
            66: GLYPH,
            10: form(b"0 0 100 100 re f"),
        },
    )
    unchecked(data)


@pytest.mark.parametrize(
    "content, resources, objects, annots",
    [
        (
            b"/Fx Do",
            b"<< /XObject << /Fx 10 0 R >> >>",
            {10: LINE.replace(b"/Form", b"/Form#FF")},
            b"",
        ),
        (b"/Fx Do", b"<< /XObject\x80 << /Fx 10 0 R >> >>", {10: LINE}, b""),
        (
            b"/G1 gs",
            b"<< /ExtGState << /G1 << /SMask\xff << /S /Luminosity /G 64 0 R >> >> >> >>",
            {64: stream(b"/Fx Do", GROUP), 10: LINE},
            b"",
        ),
        (b"", FX, {60: SQUARE.replace(b"/AP", b"/AP\xff") % b"", 10: LINE}, b"[60 0 R]"),
        (
            b"q Q",
            b"<< /Font << /F 63 0 R >> >>",
            {63: TRUETYPE.replace(b"/TrueType", b"/TrueType\xff")},
            b"",
        ),
    ],
    ids=[
        "a form's subtype written #FF",
        "a key of the resources",
        "a key of a state",
        "a key of an annotation",
        "a font's subtype",
    ],
)
def test_a_name_holding_0x80_or_0xff_in_a_dictionary_read_leaves_the_page_unchecked(
    content, resources, objects, annots
):
    """Wherever the count reads a dictionary, a key or a name it holds with
    0x80 or 0xFF is refused, written raw or escaped, which QPDF gives alike."""
    unchecked(page_file(content, resources, objects, annots=annots))


def test_an_ei_after_a_filtered_inline_image_that_ends_no_image_leaves_the_page_unchecked():
    """PDFium may end a filtered image past QPDF's EI, at the next EI it
    reads as a word; here one in a later string. An EI that ends a later
    image for QPDF is no such doubt."""
    image = b"BI /W 1 /H 1 /F /AHx ID 61> EI "
    unchecked(page_file(image + b"BT (WEIGHT) Tj ET " + DRAW_TWICE, FX, BOX))
    counted(page_file(image + DRAW_TWICE + b" " + image, FX, BOX), 2)


@pytest.mark.parametrize("key", [b"/Fx\xff", b"/Fx#FF"], ids=["raw", "escaped"])
def test_a_key_holding_0xff_in_a_compressed_object_stream_is_found(key):
    """The resources are in an object stream compressed with /FlateDecode, so
    the key is not in the file's bytes; the names are looked for in the
    object streams too."""
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300]"
            b" /Resources 9 0 R /Contents 5 0 R >>",
            5: stream(DRAW_TWICE),
            10: form(b"0 0 50 50 re f"),
        },
        [(9, b"<< /XObject << " + key + b" 10 0 R >> >>")],
        {9: 0},
        1,
        deflate=True,
    )
    assert b"Fx\xff" not in data and b"Fx#FF" not in data
    unchecked(data)


def test_a_key_after_a_string_that_holds_the_end_of_a_dictionary_is_found():
    """The names of an object are read past its strings, here one that holds
    >> and the word stream, as QPDF reads it."""
    resources = b"<< /A (>> stream endobj) /XObject << /Fx\xff 10 0 R >> >>"
    unchecked(page_file(DRAW_TWICE.replace(b"Fx", b"Fx\xff"), resources, BOX))


def test_a_name_in_the_data_of_a_stream_is_no_key():
    """Bytes of a stream's data that look like a name holding 0xFF give no
    key to look up: the count reads to the end of the dictionary."""
    image = stream(b"/Im\xff junk", b"/Type /XObject /Subtype /Image /Width 1 /Height 1")
    data = page_file(DRAW_TWICE, FX, {**BOX, 11: image})
    with pdfacts.open(data, limits=Limits(max_forms_per_page=2)) as document:
        document.pages[0]
        assert document._qpdf.parsed_streams(0) == 2
        assert document._qpdf._written_names._white == frozenset()


def two_pages(state: bytes, objects: dict[int, bytes]) -> bytes:
    """The file of the review of #271, round 3: a first page that sets the
    state /G1 by its name, a second whose content is q Q."""
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources "
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
            3: page + b"<< /ExtGState << /G1 " + state + b" >> >> /Contents 5 0 R >>",
            4: page + b"<< >> /Contents 6 0 R >>",
            5: stream(b"/G1 gs"),
            6: stream(b"q Q"),
            **objects,
        },
        1,
    )


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_a_key_of_a_state_the_count_does_not_read_is_not_resolved(order):
    """/Foo names an object QPDF warns about. A state's entries are not
    listed; only the keys PDFium takes as /Font are looked up, so the warning
    is not given and both pages pass, as on main."""
    data = two_pages(b"<< /Foo 22 0 R >>", {22: b"]"})
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        for index in order:
            assert document.pages[index].index == index
        assert document.warnings == ()


@pytest.mark.parametrize("key", [b"/Font", b"/FontX", b"/F#6Fnt"])
def test_a_type_3_font_under_a_key_pdfium_takes_as_font_counts(key):
    """PDFium takes an /ExtGState key by its first four bytes: a Type 3 font
    in the array of any key beginning with Font, however written, counts,
    beside an entry that names an object QPDF warns about."""
    state = b"<< /Foo 22 0 R " + key + b" [63 0 R 12] >>"
    data = page_file(
        b"q Q",
        b"<< /ExtGState << /G1 " + state + b" >> >>",
        {22: b"]", 63: type3_font(resources=b""), 62: GLYPH, 66: GLYPH},
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=ALL_CODES)) as document:
        document.pages[0]
        assert document._qpdf.parsed_streams(0) == ALL_CODES
        assert document.warnings == ()


def test_an_array_under_a_key_pdfium_does_not_take_as_font_does_not_count():
    """/Fon is no /Font for PDFium; a Type 3 font in its array is not reached."""
    state = b"<< /Fon [63 0 R 12] >>"
    data = page_file(
        b"q Q",
        b"<< /ExtGState << /G1 " + state + b" >> >>",
        {63: type3_font(resources=b""), 62: GLYPH, 66: GLYPH},
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
        document.pages[0]
        assert document._qpdf.parsed_streams(0) == 0


def test_more_than_32_names_pdfium_takes_as_font_leave_a_page_with_a_state_unchecked():
    """Each state is looked up for each name beginning with Font that the
    file writes; more than 32 other than /Font refuse a page that reaches a
    state, and leave one that reaches none."""
    names = {30: b"<< " + b" ".join(b"/Font%d 1" % i for i in range(33)) + b" >>"}
    unchecked(page_file(b"q Q", b"<< /ExtGState << /G1 << /LW 1 >> >> >>", names))
    with pdfacts.open(page_file(b"q Q", b"<< >>", names), limits=Limits(max_forms_per_page=1)) as d:
        assert d.pages[0].index == 0
    counted_data = page_file(
        b"q Q",
        b"<< /ExtGState << /G1 << /LW 1 >> >> >>",
        {30: names[30].replace(b" /Font32 1", b"")},
    )
    with pdfacts.open(counted_data, limits=Limits(max_forms_per_page=1)) as d:
        assert d.pages[0].index == 0


@pytest.mark.parametrize(
    "key, refused",
    [(b"/SMask", True), (b"/SMaskX", True), (b"/SM#61sk", True), (b"/SMa", False)],
    ids=["/SMask", "a key PDFium takes as /SMask", "written with #61", "no /SMask"],
)
def test_an_inline_image_of_uncertain_end_and_a_soft_mask_group(key, refused):
    """A soft mask group is something counted where its key's first four
    bytes are SMas, which PDFium takes as /SMask; the state's other entries
    are not resolved, so the one that names an object QPDF warns of gives no
    warning."""
    content = b"BI /W 6 /H 1 /CS /G /BPC 8 ID x EI % EI q Q"
    state = b"<< /Foo 22 0 R " + key + b" << /S /Luminosity /G 64 0 R >> >>"
    data = page_file(content, b"<< /ExtGState << /G1 " + state + b" >> >>", {22: b"]", 64: BOX[10]})
    if refused:
        unchecked(data)
    else:
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
            document.pages[0]
            assert document._qpdf.parsed_streams(0) == 0
            assert document.warnings == ()


# The review of #266, round 8b: names behind junk or an object placed in
# another, an ID with no BI before it, an entry PDFium cuts short.
FX_WHITE = FX.replace(b"Fx", b"Fx\xff")
DRAW_WHITE = DRAW_TWICE.replace(b"Fx", b"Fx\xff")


def repointed(data: bytes, number: int, marker: bytes) -> bytes:
    """`data` with the cross-reference entry of object `number` pointing at
    `marker`, counted from the header as an offset is."""
    header = data.index(b"%PDF-")
    table = data.rindex(b"xref\n0 ")
    line = data.index(b"\n", table + 5) + 1 + 20 * number
    return data[:line] + b"%010d" % (data.index(marker) - header) + data[line + 10 :]


@pytest.mark.parametrize("junk", [20, 200, 900])
def test_a_key_with_0xff_behind_junk_before_the_header_leaves_the_page_unchecked(junk):
    """The cross-reference counts from %PDF-, not from the file's first byte."""
    unchecked(b"x" * junk + page_file(DRAW_WHITE, FX_WHITE, BOX))


@pytest.mark.parametrize("junk", [0, 20, 900])
def test_a_key_pdfium_takes_as_font_behind_junk_counts(junk):
    """/FontX behind junk is found like the names holding 0xFF."""
    state = b"<< /FontX [63 0 R 12] >>"
    data = page_file(
        b"q Q",
        b"<< /ExtGState << /G1 " + state + b" >> >>",
        {63: type3_font(resources=b""), 62: GLYPH, 66: GLYPH},
    )
    with pdfacts.open(b"x" * junk + data, limits=Limits(max_forms_per_page=ALL_CODES)) as d:
        d.pages[0]
        assert d._qpdf.parsed_streams(0) == ALL_CODES


def test_a_key_with_0xff_after_an_object_placed_inside_a_string_leaves_the_page_unchecked():
    """The cross-reference places object 12 inside a string of the page's
    resources, before the key: the page's object is read to where it
    closes, not to object 12."""
    resources = b"<< /A (12 0 obj null endobj) " + FX_WHITE[3:]
    data = page_file(DRAW_WHITE, resources, {**BOX, 12: b"null"})
    data = repointed(data, 12, b"12 0 obj null endobj)")
    with pdfacts.open(data) as document:
        assert document._qpdf._unwalked.get_xref_table()[(12, 0)].offset == data.index(
            b"12 0 obj null endobj)"
        )
    unchecked(data)


@pytest.mark.parametrize("opened, refused", [(3, False), (40, True)])
def test_objects_that_do_not_close_beyond_the_bound_leave_the_page_unchecked(opened, refused):
    """Each object is read to where it closes. Objects the page does not use
    that open an array and never close it each read on to the end of the
    file: 3 read it fewer than 4 times, 40 more, and the page is refused,
    though it counts 2 otherwise."""
    unclosed = {20 + i: b"[ /N%d" % i for i in range(opened)}
    data = page_file(DRAW_TWICE, FX, {**BOX, **unclosed, 60: b"(" + b"p" * 4000 + b")"})
    if refused:
        unchecked(data)
    else:
        counted(data, 2)
    with pdfacts.open(data) as document:
        assert document.warnings == ()


@pytest.mark.parametrize(
    "content",
    [b"ID " + DRAW_TWICE + b" EI", b"BI /W 6 /H 1 q ID " + DRAW_TWICE + b" EI"],
    ids=["no BI", "BI ended by q"],
)
def test_an_id_with_no_image_header_leaves_the_page_unchecked(content):
    """QPDF begins an inline image at any ID, PDFium only after a BI's
    header, and draws both forms the image's data hides from QPDF."""
    unchecked(page_file(content, FX, BOX))


def test_an_id_with_no_image_header_in_a_form_leaves_the_page_unchecked():
    resources = b"<< /XObject << /Fy 11 0 R >> >>"
    inner = form(b"ID " + DRAW_TWICE + b" EI", FX)
    unchecked(page_file(b"/Fy Do", resources, {**BOX, 11: inner}))


@pytest.mark.parametrize(
    "written, refused", [(300 + 2, True), (256, True), (255, False), (2, False)]
)
def test_an_image_entry_longer_than_pdfium_keeps_leaves_the_page_unchecked(written, refused):
    """/W written with `written` bytes, zeros before the size of the data.
    PDFium keeps the first 255 bytes of a word: of 302, 0, so that it ends
    the image at the first EI and draws the form; QPDF reads the whole
    number and an image that ends at the last EI, as the bytes after the
    forms are no content. Of 255 bytes or fewer, both read the same size."""
    samples = b"EI /Fx Do /Fx Do \x01\x02\x03 "
    width = b"%0*d" % (written, len(samples))
    content = b"BI /W " + width + b" /H 1 /CS /G /BPC 8 ID " + samples + b"EI"
    data = page_file(content, FX, BOX)
    if refused:
        unchecked(data)
    else:
        with pdfacts.open(data, limits=Limits(max_forms_per_page=1)) as document:
            document.pages[0]
            assert document._qpdf.parsed_streams(0) == 0


def test_bytes_after_the_size_of_an_image_that_are_no_white_space_leave_the_page_unchecked():
    """One gray sample of 8 bits, then EI and the form drawn twice: PDFium
    ends the image at that EI and draws it; QPDF reads on to the last EI, as
    the bytes after the forms are no content, and hides them."""
    content = b"BI /W 1 /H 1 /CS /G /BPC 8 ID a EI /Fx Do /Fx Do \x01\x02\x03 EI"
    unchecked(page_file(content, FX, BOX))


@pytest.mark.parametrize("after", [b"\n", b" \n\x00", b"\x80\xff "])
def test_white_space_after_the_size_of_an_image_is_counted(after):
    """Only white space, as PDFium reads it, between the size and QPDF's EI."""
    content = b"BI /W 1 /H 1 /CS /G /BPC 8 ID a" + after + b"EI " + DRAW_TWICE
    counted(page_file(content, FX, BOX), 2)


def shared_resources(resources: bytes, objects: dict[int, bytes], *, inherited=False) -> bytes:
    """Three pages that share the resources, each drawing `q Q`: the indirect
    object 30, or written in place in /Pages, which they inherit."""
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100]"
    pages = b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R] /Count 3"
    if inherited:
        pages += b" /Resources " + resources
    else:
        page += b" /Resources 30 0 R"
        objects = {**objects, 30: resources}
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: pages + b" >>",
            **{n: page + b" /Contents 6 0 R >>" for n in (3, 4, 5)},
            6: stream(b"q Q"),
            **objects,
        },
        1,
    )


@pytest.mark.parametrize(
    "inherited, owner", [(False, ("obj", (30, 0))), (True, ("obj", (2, 0), "/Resources"))]
)
def test_the_fonts_of_shared_resources_are_walked_once_and_count_on_every_page(
    monkeypatch, inherited, owner
):
    """The Type 3 fonts of the resources pages share, an object or written in
    place in one, are found once for the document; each page counts them,
    the same as a walk of its own."""
    walks = []
    real = qpdf_backend._ParsedStreams._walk

    def walk(self, resources, owner, reached):
        walks.append(owner)
        return real(self, resources, owner, reached)

    monkeypatch.setattr(qpdf_backend._ParsedStreams, "_walk", walk)
    data = shared_resources(
        b"<< /Font << /T 63 0 R /H 70 0 R >> /ExtGState << /G1 << /Font [63 0 R 12] >> >> >>",
        {63: type3_font(resources=b""), 62: GLYPH, 66: GLYPH, 70: b"<< /Type /Font >>"},
        inherited=inherited,
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=ALL_CODES)) as document:
        counts = [document._qpdf.parsed_streams(i) for i in range(3)]
        assert document.warnings == ()
    assert counts == [ALL_CODES] * 3
    assert walks == [owner]


def test_a_walk_that_refuses_is_walked_again_and_refuses_on_every_page(monkeypatch):
    """A walk that refuses is not kept: each page that shares the resources
    walks them and is refused."""
    walks = []
    real = qpdf_backend._ParsedStreams._walk

    def walk(self, resources, owner, reached):
        walks.append(owner)
        return real(self, resources, owner, reached)

    monkeypatch.setattr(qpdf_backend._ParsedStreams, "_walk", walk)
    data = shared_resources(b"<< /Font << /T\xff 63 0 R >> >>", {63: type3_font(resources=b"")})
    with pdfacts.open(data) as document:
        assert [document._qpdf.parsed_streams(i) for i in range(3)] == [None] * 3
    assert walks == [("obj", (30, 0))] * 3
