"""max_content_bytes_per_page (#213, decision of 2026-12-24): decoded content bytes
of one page, sized before QPDF parses it, before PDFium loads the page.

Every file is built here by code from its parameters (byte-level builder,
synthetic.builder). Expected values come from construction parameters
(AGENTS.md, rule 2). Synthetic test inputs only.
"""

from __future__ import annotations

import base64
import contextlib
import json
import subprocess
import sys
import zlib

import pytest

import pdfacts
from pdfacts import (
    DisplayColour,
    LimitExceededError,
    Limits,
    LimitUncheckedError,
    Rect,
    Unknown,
    UnknownReason,
)
from pdfacts.backends import pdfium
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream

# --- Builders (synthetic inputs) --------------------------------------------------


def padded(base: bytes, total: int) -> bytes:
    """`base` padded with a comment of zeros to exact byte length `total`."""
    assert base.endswith(b" ") and total >= len(base) + 2
    return base + b"%" + b"0" * (total - len(base) - 2) + b"\n"


def form_body(body: bytes, extra: bytes = b"") -> bytes:
    return stream(body, b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]" + extra)


def flate_part(raw: bytes, extra: bytes = b"") -> bytes:
    return stream(zlib.compress(raw), b"/Filter /FlateDecode" + extra)


def page_pdf(
    parts: list[bytes],
    *,
    resources: bytes = b"<< >>",
    objects: dict[int, bytes] | None = None,
    annots: bytes = b"",
) -> bytes:
    """One page of 400x300 whose /Contents is `parts` (stream objects or raw bytes)."""
    objects = dict(objects or {})
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>"
    refs = []
    for i, part in enumerate(parts):
        num = 50 + i
        objects.setdefault(num, part if part.startswith(b"<<") else stream(part))
        refs.append(b"%d 0 R" % num)
    contents = refs[0] if len(refs) == 1 else b"[" + b" ".join(refs) + b"]"
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources " + resources
    page += b" /Contents " + contents
    if annots:
        page += b" /Annots " + annots
    objects[4] = page + b" >>"
    return build(objects, 1)


def assert_passes(data: bytes, limit: int) -> None:
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=limit)) as document:
        document.pages[0]


def assert_bytes_exceeded(data: bytes, limit: int, monkeypatch=None) -> LimitExceededError:
    def must_not_load(*args, **kwargs):
        raise AssertionError("PDFium loaded the page")

    scope = monkeypatch.context() if monkeypatch is not None else contextlib.nullcontext(None)
    with scope as mp:
        if mp is not None:
            mp.setattr(pdfium.PdfiumDocument, "_read_page", must_not_load)
        with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=limit)) as document:
            with pytest.raises(LimitExceededError) as raised:
                document.pages[0]
    error = raised.value
    assert (error.limit, error.allowed) == ("max_content_bytes_per_page", limit)
    assert error.found == limit + 1
    return error


def assert_unchecked(data: bytes, limit: int = 1_000_000, monkeypatch=None) -> LimitUncheckedError:
    def must_not_load(*args, **kwargs):
        raise AssertionError("PDFium loaded the page")

    scope = monkeypatch.context() if monkeypatch is not None else contextlib.nullcontext(None)
    with scope as mp:
        if mp is not None:
            mp.setattr(pdfium.PdfiumDocument, "_read_page", must_not_load)
        with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=limit)) as document:
            with pytest.raises(LimitUncheckedError) as raised:
                document.pages[0]
    error = raised.value
    assert error.limit == "max_content_bytes_per_page"
    assert error.allowed == limit
    assert isinstance(error.reason, Unknown)
    return error


# --- Limit value and defaults ------------------------------------------------------


def test_off_by_default_and_positive_int_validation():
    assert Limits().max_content_bytes_per_page is None
    assert Limits(max_content_bytes_per_page=1).max_content_bytes_per_page == 1
    assert Limits(max_content_bytes_per_page=sys.maxsize).max_content_bytes_per_page == sys.maxsize
    assert Limits(max_content_bytes_per_page=10**400).max_content_bytes_per_page == 10**400


@pytest.mark.parametrize("value", [0, -1, -1000])
def test_non_positive_limit_raises_value_error(value):
    with pytest.raises(ValueError):
        Limits(max_content_bytes_per_page=value)


@pytest.mark.parametrize("value", [True, False, 1.5, "10"])
def test_non_integer_limit_raises_type_error(value):
    with pytest.raises(TypeError):
        Limits(max_content_bytes_per_page=value)


# --- Page content and exact boundary ----------------------------------------------


def test_unfiltered_page_at_limit_is_read_and_one_byte_less_refused(monkeypatch):
    raw = b"0 0 10 10 re f 20 20 10 10 re f"
    data = page_pdf([raw])
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=len(raw))) as doc:
        found = pdfacts.paths(doc, 0)
    assert isinstance(found, tuple) and len(found) == 2, found
    assert found[0].subpaths[0].rect == Rect(0.0, 0.0, 10.0, 10.0)
    assert found[1].subpaths[0].rect == Rect(20.0, 20.0, 30.0, 30.0)
    assert found[0].fill_colour == DisplayColour(0, 0, 0, 255)
    assert_bytes_exceeded(data, len(raw) - 1, monkeypatch)


def test_flate_page_at_limit_and_below(monkeypatch):
    raw = padded(b"0 0 5 5 re f ", 5_000)
    data = page_pdf([flate_part(raw)])
    assert_passes(data, len(raw))
    assert_bytes_exceeded(data, len(raw) - 1, monkeypatch)


def test_large_int_bounds_do_not_overflow_inflater():
    raw = b"0 0 5 5 re f "
    data = page_pdf([flate_part(raw)])
    assert_passes(data, sys.maxsize)
    assert_passes(data, 10**400)


def test_page_parts_sum_passes_while_each_alone_does_not(monkeypatch):
    part1 = padded(b"0 0 2 2 re f ", 600)
    part2 = padded(b"30 30 2 2 re f ", 600)
    data = page_pdf([part1, part2])
    # Each part alone fits in 1000, their sum 1200 does not.
    assert len(part1) < 1_000 and len(part2) < 1_000
    assert_bytes_exceeded(data, 1_000, monkeypatch)
    # Exact sum passes (no joining space counted) and one byte less fails.
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=1_200)) as doc:
        found = pdfacts.paths(doc, 0)
    assert isinstance(found, tuple) and len(found) == 2, found
    assert found[0].subpaths[0].rect == Rect(0.0, 0.0, 2.0, 2.0)
    assert found[1].subpaths[0].rect == Rect(30.0, 30.0, 32.0, 32.0)
    assert_bytes_exceeded(data, 1_199)


# --- Counted kinds -----------------------------------------------------------------


@pytest.mark.parametrize("compressed_form", [False, True], ids=["plain-form", "flate-form"])
def test_form_drawn_twice_is_counted_twice(compressed_form, monkeypatch):
    form_raw = padded(b"0 0 4 4 re f ", 700)
    form_dict = b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
    form_obj = (
        stream(form_raw, form_dict)
        if not compressed_form
        else stream(zlib.compress(form_raw), form_dict + b" /Filter /FlateDecode")
    )
    page_raw = b"1 0 0 1 0 0 cm /X Do 1 0 0 1 50 0 cm /X Do "
    data = page_pdf(
        [page_raw],
        resources=b"<< /XObject << /X 10 0 R >> >>",
        objects={10: form_obj},
    )
    size = len(page_raw) + 2 * len(form_raw)
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=size)) as doc:
        found = pdfacts.paths(doc, 0)
    assert isinstance(found, tuple) and len(found) == 2, found
    assert found[0].subpaths[0].rect == Rect(0.0, 0.0, 4.0, 4.0)
    assert found[1].subpaths[0].rect == Rect(50.0, 0.0, 54.0, 4.0)
    assert_bytes_exceeded(data, size - 1, monkeypatch)
    # One draw's bytes plus the page is not enough for two draws.
    assert_bytes_exceeded(data, len(page_raw) + len(form_raw))


PATTERN_DICT = (
    b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1"
    b" /BBox [0 0 10 10] /XStep 10 /YStep 10 /Resources << >>"
)


def test_tiling_pattern_counted_once(monkeypatch):
    pat_raw = padded(b"0 0 1 1 re f ", 500)
    page_raw = b"/Pattern cs /P0 scn 10 10 30 30 re f /Pattern cs /P0 scn 50 10 30 30 re f"
    data = page_pdf(
        [page_raw],
        resources=b"<< /Pattern << /P0 61 0 R >> >>",
        objects={61: stream(pat_raw, PATTERN_DICT)},
    )
    size = len(page_raw) + len(pat_raw)
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=size)) as doc:
        found = pdfacts.paths(doc, 0)
    assert isinstance(found, tuple) and len(found) == 2, found
    assert_bytes_exceeded(data, size - 1, monkeypatch)


GROUP_DICT = (
    b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
    b" /Group << /S /Transparency /CS /DeviceGray >> /Resources << >>"
)


def test_soft_mask_group_counted_once(monkeypatch):
    group_raw = padded(b"0 0 10 10 re f ", 600)
    page_raw = b"/G1 gs 0 10 10 10 re f /G1 gs 20 10 10 10 re f"
    data = page_pdf(
        [page_raw],
        resources=b"<< /ExtGState << /G1 << /SMask << /S /Luminosity /G 64 0 R >> >> >> >>",
        objects={64: stream(group_raw, GROUP_DICT)},
    )
    size = len(page_raw) + len(group_raw)
    assert_passes(data, size)
    assert_bytes_exceeded(data, size - 1, monkeypatch)


def test_type3_glyph_procedures_counted_once_each(monkeypatch):
    p1 = padded(b"100 0 0 0 100 100 d1 0 0 10 10 re f ", 400)
    p2 = padded(b"100 0 0 0 100 100 d1 0 0 8 8 re f ", 550)
    font_obj = (
        b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 100 100] /FontMatrix [0.01 0 0 0.01 0 0]"
        b" /CharProcs << /a 62 0 R /b 66 0 R >> /Encoding << /Differences [97 /a /b] >>"
        b" /FirstChar 97 /LastChar 98 /Widths [100 100] /Resources << >> >>"
    )
    page_raw = b"0 0 10 10 re f"
    data = page_pdf(
        [page_raw],
        resources=b"<< /Font << /F1 63 0 R >> >>",
        objects={62: stream(p1), 66: stream(p2), 63: font_obj},
    )
    # Each procedure once (not 257 times the largest procedure).
    size = len(page_raw) + len(p1) + len(p2)
    assert_passes(data, size)
    assert_bytes_exceeded(data, size - 1, monkeypatch)


def test_appearance_counted_once_per_annotation(monkeypatch):
    app_raw = padded(b"0 0 5 5 re f ", 450)
    page_raw = b"1 0 0 rg 0 0 10 10 re f"
    objects = {
        70: form_body(app_raw),
        71: b"<< /Type /Annot /Subtype /Square /Rect [0 0 50 50] /AP << /N 70 0 R >> >>",
        72: b"<< /Type /Annot /Subtype /Square /Rect [60 60 110 110] /AP << /N 70 0 R >> >>",
    }
    one = page_pdf([page_raw], objects=objects, annots=b"[71 0 R]")
    size_one = len(page_raw) + len(app_raw)
    assert_passes(one, size_one)
    assert_bytes_exceeded(one, size_one - 1, monkeypatch)

    two = page_pdf([page_raw], objects=objects, annots=b"[71 0 R 72 0 R]")
    size_two = len(page_raw) + 2 * len(app_raw)
    assert_passes(two, size_two)
    assert_bytes_exceeded(two, size_two - 1, monkeypatch)


def test_hidden_appearance_also_counted(monkeypatch):
    # `max_forms_per_page` counts hidden annotations' appearances too.
    app_raw = padded(b"0 0 5 5 re f ", 450)
    page_raw = b"0 0 10 10 re f"
    data = page_pdf(
        [page_raw],
        objects={
            70: form_body(app_raw),
            71: b"<< /Type /Annot /Subtype /Square /F 2 /Rect [0 0 50 50] /AP << /N 70 0 R >> >>",
        },
        annots=b"[71 0 R]",
    )
    size = len(page_raw) + len(app_raw)
    assert_passes(data, size)
    assert_bytes_exceeded(data, size - 1, monkeypatch)


# --- Filters -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("part_maker", "label"),
    [
        pytest.param(lambda raw: flate_part(raw), "flate", id="flate"),
        pytest.param(
            lambda raw: stream(raw.hex().encode() + b">", b"/Filter /ASCIIHexDecode"),
            "hex",
            id="asciihex",
        ),
        pytest.param(
            lambda raw: stream(base64.a85encode(raw) + b"~>", b"/Filter /ASCII85Decode"),
            "a85",
            id="ascii85",
        ),
        pytest.param(
            lambda raw: stream(
                (zlib.compress(raw)).hex().encode() + b">",
                b"/Filter [/ASCIIHexDecode /FlateDecode]",
            ),
            "hex-flate",
            id="asciihex-flate",
        ),
        pytest.param(
            lambda raw: stream(
                base64.a85encode(zlib.compress(raw)) + b"~>",
                b"/Filter [/ASCII85Decode /FlateDecode]",
            ),
            "a85-flate",
            id="ascii85-flate",
        ),
        pytest.param(
            lambda raw: stream(
                (base64.a85encode(raw) + b"~>").hex().encode() + b">",
                b"/Filter [/ASCIIHexDecode /ASCII85Decode]",
            ),
            "hex-a85",
            id="asciihex-ascii85-list",
        ),
    ],
)
def test_supported_filters_count_decoded_length(part_maker, label):
    raw = b"0 0 7 7 re f 10 10 m 20 20 l S "
    data = page_pdf([part_maker(raw)])
    size = len(raw)
    assert_passes(data, size)
    # One byte below the construction length is exceeded.
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=size - 1)) as doc:
        with pytest.raises(LimitExceededError) as raised:
            doc.pages[0]
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_content_bytes_per_page",
        size - 1,
        size,
    )


def test_no_filter_and_empty_filter_array_count_raw_length():
    raw = b"0 0 3 3 re f"
    for extra in (b"", b"/Filter []"):
        data = page_pdf([stream(raw, extra)])
        assert_passes(data, len(raw))


def test_flate_with_predictor_counts_bytes_before_predictor():
    # Four PNG rows: filter byte 0 and six bytes per row = 28 bytes before predictor.
    pre_predictor = (b"\x00" + b"\x11\x22\x33\x44\x55\x66") * 4
    assert len(pre_predictor) == 28
    data = page_pdf(
        [
            flate_part(
                pre_predictor,
                b" /DecodeParms << /Predictor 15 /Colors 1 /BitsPerComponent 8 /Columns 6 >>",
            )
        ]
    )
    assert_passes(data, len(pre_predictor))
    with pdfacts.open(
        data, limits=Limits(max_content_bytes_per_page=len(pre_predictor) - 1)
    ) as doc:
        with pytest.raises(LimitExceededError):
            doc.pages[0]


@pytest.mark.parametrize("tail", [b"\n", b"\r", b"\r\n"], ids=["lf", "cr", "crlf"])
def test_one_line_end_after_flate_end_is_clean(tail):
    raw = b"0 0 9 9 re f"
    part = stream(zlib.compress(raw) + tail, b"/Filter /FlateDecode")
    data = page_pdf([part])
    assert_passes(data, len(raw))
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=len(raw) - 1)) as doc:
        with pytest.raises(LimitExceededError):
            doc.pages[0]


def test_bytes_after_flate_end_beyond_line_end_are_damaged_undetermined():
    raw = b"0 0 9 9 re f"
    part = stream(zlib.compress(raw) + b"\n\n", b"/Filter /FlateDecode")
    assert_unchecked(page_pdf([part]))


def test_truncated_flate_is_damaged_undetermined(monkeypatch):
    raw = b"0 0 9 9 re f " * 100
    comp = zlib.compress(raw)
    part = stream(comp[: len(comp) // 3], b"/Filter /FlateDecode")
    error = assert_unchecked(page_pdf([part]), limit=100_000, monkeypatch=monkeypatch)
    assert "damaged" in error.reason.detail or "early" in error.reason.detail


def test_damaged_flate_after_passing_limit_gives_exceeded(monkeypatch):
    raw = b"0 0 9 9 re f " * 2000
    comp = zlib.compress(raw) + b"GARBAGE"
    # Limit is far below the inflated size: the bound is passed before damage is reached.
    data = page_pdf([stream(comp, b"/Filter /FlateDecode")])
    assert_bytes_exceeded(data, 100, monkeypatch)


@pytest.mark.parametrize(
    "extra",
    [
        b"/Filter /LZWDecode",
        b"/Filter /RunLengthDecode",
        b"/Filter /DCTDecode",
        b"/Filter /Crypt",
        b"/Filter /NoSuchFilterXYZ",
        b"/Filter [/FlateDecode /ASCIIHexDecode]",
        b"/Filter [/FlateDecode /FlateDecode]",
        b"/Filter [/FlateDecode /LZWDecode]",
        b"/Filter 123",
        b"/Filter [/FlateDecode 1]",
        b"/F (external.dat)",
        b"/F << /F (external.dat) >>",
    ],
    ids=[
        "lzw",
        "runlength",
        "dct",
        "crypt",
        "unknown",
        "flate-before-ascii",
        "two-flate",
        "flate-lzw",
        "filter-int",
        "filter-array-nonname",
        "F-name",
        "F-dict",
    ],
)
def test_unbounded_filter_or_external_file_is_unchecked(extra, monkeypatch):
    part = stream(zlib.compress(b"0 0 5 5 re f"), extra)
    error = assert_unchecked(page_pdf([part]), limit=1_000_000, monkeypatch=monkeypatch)
    assert error.reason.detail


@pytest.mark.parametrize(
    "part",
    [
        stream(b"GG>", b"/Filter /ASCIIHexDecode"),
        stream(b"!z!~>", b"/Filter /ASCII85Decode"),
        stream(b"~~~~~", b"/Filter /ASCII85Decode"),
    ],
    ids=["bad-hex-digit", "z-in-group", "bad-tilde"],
)
def test_malformed_ascii_data_is_undetermined(part, monkeypatch):
    assert_unchecked(page_pdf([part]), limit=1_000_000, monkeypatch=monkeypatch)


# --- Both limits, open(), caching, off --------------------------------------------


def test_both_limits_bytes_passed_first(monkeypatch):
    page_raw = padded(b"0 0 1 1 re f ", 20_000) + b"/X Do /X Do"
    data = page_pdf(
        [page_raw],
        resources=b"<< /XObject << /X 10 0 R >> >>",
        objects={10: form_body(b"0 0 2 2 re f")},
    )

    def must_not_load(*args, **kwargs):
        raise AssertionError("PDFium loaded the page")

    monkeypatch.setattr(pdfium.PdfiumDocument, "_read_page", must_not_load)
    for limits in (
        Limits(max_forms_per_page=1, max_content_bytes_per_page=5_000),
        Limits(max_content_bytes_per_page=5_000, max_forms_per_page=1),
    ):
        with pdfacts.open(data, limits=limits) as doc:
            with pytest.raises(LimitExceededError) as raised:
                doc.pages[0]
        assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
            "max_content_bytes_per_page",
            5_000,
            5_001,
        )


def test_both_limits_forms_passed_first():
    page_raw = b"/X Do /X Do /X Do "
    form_raw = b"0 0 2 2 re f"
    data = page_pdf(
        [page_raw],
        resources=b"<< /XObject << /X 10 0 R >> >>",
        objects={10: form_body(form_raw)},
    )
    for limits in (
        Limits(max_forms_per_page=2, max_content_bytes_per_page=100_000),
        Limits(max_content_bytes_per_page=100_000, max_forms_per_page=2),
    ):
        with pdfacts.open(data, limits=limits) as doc:
            with pytest.raises(LimitExceededError) as raised:
                doc.pages[0]
        error = raised.value
        assert (error.limit, error.allowed) == ("max_forms_per_page", 2)
        assert error.found > 2


def test_only_byte_limit_never_refuses_on_form_count(monkeypatch):
    page_raw = b" ".join([b"/X Do"] * 10)
    form_raw = b"0 0 2 2 re f"
    data = page_pdf(
        [page_raw],
        resources=b"<< /XObject << /X 10 0 R >> >>",
        objects={10: form_body(form_raw)},
    )
    expected_bytes = len(page_raw) + 10 * len(form_raw)

    def must_not_run(self, index):
        raise AssertionError("parsed_streams should not run for the byte limit alone")

    monkeypatch.setattr(QpdfDocument, "parsed_streams", must_not_run)
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=expected_bytes)) as doc:
        assert isinstance(pdfacts.paths(doc, 0), tuple)


def test_without_byte_limit_nothing_extra_runs(monkeypatch):
    def must_not_walk(*args, **kwargs):
        raise AssertionError("byte walk ran without the limit")

    def must_not_size(*args, **kwargs):
        raise AssertionError("stream sized without the limit")

    monkeypatch.setattr(QpdfDocument, "parsed_content", must_not_walk)
    monkeypatch.setattr(qpdf_backend, "_content_bytes_of", must_not_size)
    raw = b"0 0 10 10 re f"
    data = page_pdf([raw])
    with pdfacts.open(data) as doc:
        assert isinstance(pdfacts.paths(doc, 0), tuple)
    with pdfacts.open(data, limits=Limits(max_forms_per_page=50)) as doc:
        assert isinstance(pdfacts.paths(doc, 0), tuple)


def test_open_refuses_qpdf_unknown_for_either_limit(monkeypatch):
    original = QpdfDocument.page_count
    monkeypatch.setattr(QpdfDocument, "page_count", lambda self: original(self) + 1)
    data = page_pdf([b"0 0 10 10 re f"])
    with pytest.raises(LimitUncheckedError) as raised:
        pdfacts.open(data, limits=Limits(max_content_bytes_per_page=10_000))
    assert (raised.value.limit, raised.value.allowed) == ("max_content_bytes_per_page", 10_000)
    assert raised.value.reason.reason is UnknownReason.ENGINES_DISAGREE

    with pytest.raises(LimitUncheckedError) as both:
        pdfacts.open(data, limits=Limits(max_forms_per_page=10, max_content_bytes_per_page=10_000))
    assert both.value.limit == "max_forms_per_page"


def test_page_walked_once_and_failures_not_cached(monkeypatch):
    raw = b"0 0 10 10 re f"
    calls = []
    real = QpdfDocument.parsed_content

    def counting(self, index, max_forms, max_bytes):
        calls.append((index, max_forms, max_bytes))
        return real(self, index, max_forms, max_bytes)

    monkeypatch.setattr(QpdfDocument, "parsed_content", counting)
    data = page_pdf([raw])
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=len(raw))) as doc:
        doc.pages[0]
        doc.pages[0]
        assert isinstance(pdfacts.paths(doc, 0), tuple)
    assert calls == [(0, None, len(raw))]

    calls.clear()
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=len(raw) - 1)) as doc:
        for _ in range(2):
            with pytest.raises(LimitExceededError):
                doc.pages[0]
    assert len(calls) == 2


def test_readers_and_render_refused_before_page_load(monkeypatch):
    raw = b"0 0 10 10 re f 20 20 10 10 re f"
    data = page_pdf([raw])
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=len(raw) - 1)) as doc:
        for reader in (
            lambda: pdfacts.paths(doc, 0),
            lambda: pdfacts.images(doc, 0),
            lambda: pdfacts.glyphs(doc, 0),
            lambda: doc.pages[0].render(scale=1.0),
            lambda: doc.pages[0].geometry,
        ):
            with pytest.raises(LimitExceededError):
                reader()


def test_deadline_checked_after_walk(monkeypatch, clock):
    raw = b"0 0 10 10 re f"
    data = page_pdf([raw])
    now = [0.0]
    real = QpdfDocument.parsed_content

    def slow(self, index, max_forms, max_bytes):
        now[0] = 10.0
        return real(self, index, max_forms, max_bytes)

    monkeypatch.setattr(QpdfDocument, "parsed_content", slow)
    clock(lambda: now[0])
    limits = Limits(max_content_bytes_per_page=len(raw), deadline_seconds=5)
    with pdfacts.open(data, limits=limits) as doc:
        with pytest.raises(LimitExceededError) as raised:
            doc.pages[0]
    assert raised.value.limit == "deadline_seconds"


# --- Child-process memory bound on the issue's two 8 KB files ------------------------

_CHILD = r"""
import json
import os
import resource
import sys
import threading

CAP = 100 * 2**20
LIMIT = 1 << 20
FACTOR = 1 if sys.platform == "darwin" else 1024
done = threading.Event()


def watch():
    while not done.is_set():
        if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR > CAP:
            os._exit(70)
        done.wait(0.01)


threading.Thread(target=watch, daemon=True).start()

import pdfacts

data = sys.stdin.buffer.read()
outcome = None
try:
    with pdfacts.open(data, limits=pdfacts.Limits(max_content_bytes_per_page=LIMIT)) as doc:
        try:
            if sys.argv[1] == "paths":
                pdfacts.paths(doc, 0)
            else:
                doc.pages[0]
            outcome = {"raised": None}
        except pdfacts.LimitExceededError as e:
            outcome = {
                "raised": "LimitExceededError", "limit": e.limit,
                "allowed": e.allowed, "found": e.found,
            }
        except Exception as e:
            outcome = {"raised": type(e).__name__, "detail": str(e)[:200]}
finally:
    done.set()
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
print(json.dumps({"outcome": outcome, "peak_bytes": peak}))
"""

_SMALL_PARENT = (
    "import subprocess, sys; data = sys.stdin.buffer.read(); "
    "r = subprocess.run([sys.executable, '-c', sys.argv[1], sys.argv[2]], "
    "input=data, timeout=120); "
    "sys.exit(r.returncode)"
)


def _issue_files() -> list[tuple[str, bytes]]:
    # Issue #213: an 8 KB file in the PDF whose content decodes to 8 MB.
    ones = b"1 " * (4 * 1024 * 1024)
    array = b"[" + b"1 " * (4 * 1024 * 1024) + b"]"
    out = []
    for label, raw in (("ones-8mib", ones), ("array-8mib", array)):
        part = flate_part(raw)
        assert len(zlib.compress(raw)) < 20_000  # compressed stream is ~8 KB
        out.append((label, page_pdf([part])))
    return out


@pytest.mark.parametrize("label_index", [0, 1], ids=["ones", "array"])
@pytest.mark.parametrize("entry", ["page", "paths"])
def test_issue_8kb_files_refused_at_once_under_100_mib(label_index, entry):
    label, data = _issue_files()[label_index]
    assert len(data) < 20_000  # whole file stays in the ~8 KB scale of the issue
    done = subprocess.run(
        [sys.executable, "-c", _SMALL_PARENT, _CHILD, entry],
        input=data,
        capture_output=True,
        timeout=180,
        check=True,
    )
    report = json.loads(done.stdout.decode().strip().splitlines()[-1])
    out = report["outcome"]
    assert out is not None and out["raised"] == "LimitExceededError", (label, out)
    assert (out["limit"], out["allowed"], out["found"]) == (
        "max_content_bytes_per_page",
        1 << 20,
        (1 << 20) + 1,
    ), out
    assert report["peak_bytes"] < 100 * 2**20, report
