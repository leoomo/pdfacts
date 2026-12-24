"""max_content_bytes_per_page: decoded content bytes counted before PDFium loads the page.

Every file is built with the byte-level builder and every expected size is a
length of the bytes given to the construction (AGENTS.md, rule 2), under the
Decision of 2026-12-24 in issue #213.
"""

from __future__ import annotations

import base64
import subprocess
import sys
import zlib

import pytest

import pdfacts
from pdfacts import LimitExceededError, Limits, LimitUncheckedError, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_module
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

PATH_OPS = b"0 0 m 10 0 l S\n"


def pad_to(data: bytes, size: int) -> bytes:
    """`data` followed by white space to exactly `size` bytes."""
    assert size >= len(data)
    return data + b" " * (size - len(data))


def comment_pad(size: int) -> bytes:
    """A PDF comment of exactly `size` bytes (size >= 2): '%' and 'x' characters."""
    assert size >= 2
    return b"%" + b"x" * (size - 1)


def form(content: bytes, resources: bytes = b"", extra: bytes = b"") -> bytes:
    entries = b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
    if resources:
        entries += b" /Resources " + resources
    if extra:
        entries += b" " + extra
    return stream(content, entries)


def flate_form(payload: bytes, resources: bytes = b"") -> bytes:
    return form(zlib.compress(payload), resources, b"/Filter /FlateDecode")


def flate_stream(payload: bytes, extra: bytes = b"") -> bytes:
    entries = b"/Filter /FlateDecode"
    if extra:
        entries += b" " + extra
    return stream(zlib.compress(payload), entries)


def page_pdf(
    content_obj: bytes | None = None,
    resources: bytes = b"<< >>",
    objects: dict[int, bytes] | None = None,
    *,
    annots: bytes = b"",
    contents_ref: bytes = b"5 0 R",
    font: bool = False,
) -> bytes:
    if font:
        assert resources == b"<< >>"
        resources = b"<< /Font << /F1 70 0 R >> >>"
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Resources "
        + resources
        + b" /Contents "
        + contents_ref
        + b" "
        + (b"/Annots " + annots + b" " if annots else b"")
        + b">>"
    )
    whole = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        4: page,
        5: content_obj if content_obj is not None else stream(b""),
    }
    if font:
        whole[70] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    whole.update(objects or {})
    return build(whole, 1)


def read_page(data: bytes, limit: int) -> pdfacts.Document:
    document = pdfacts.open(data, limits=Limits(max_content_bytes_per_page=limit))
    document.pages[0]
    return document


def expect_exceeded(data: bytes, limit: int) -> None:
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=limit)) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    error = raised.value
    assert error.limit == "max_content_bytes_per_page"
    assert error.allowed == limit
    assert error.found == limit + 1


def expect_unchecked(data: bytes, limit: int) -> LimitUncheckedError:
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=limit)) as document:
        with pytest.raises(LimitUncheckedError) as raised:
            document.pages[0]
    error = raised.value
    assert error.limit == "max_content_bytes_per_page"
    assert error.allowed == limit
    assert isinstance(error.reason, Unknown)
    assert error.reason.reason is UnknownReason.UNREADABLE
    assert error.reason.detail
    return error


class CountingZlib:
    """A stand-in for the zlib module in the backend that counts inflaters made."""

    error = zlib.error

    def __init__(self) -> None:
        self.made = 0

    def decompressobj(self):
        self.made += 1
        return zlib.decompressobj()


# --- Limits field ------------------------------------------------------------


def test_field_is_off_by_default_and_accepts_zero_and_huge_bounds():
    assert Limits().max_content_bytes_per_page is None
    assert Limits(max_content_bytes_per_page=0).max_content_bytes_per_page == 0
    assert Limits(max_content_bytes_per_page=sys.maxsize).max_content_bytes_per_page == sys.maxsize
    assert Limits(max_content_bytes_per_page=2**128).max_content_bytes_per_page == 2**128


@pytest.mark.parametrize("value", [-1, -10_000])
def test_negative_byte_limit_is_refused(value):
    with pytest.raises(ValueError, match="max_content_bytes_per_page"):
        Limits(max_content_bytes_per_page=value)


@pytest.mark.parametrize("value", [1.0, 1.5, "100", True, False, b"10", [10]])
def test_non_int_byte_limit_is_refused(value):
    with pytest.raises(TypeError, match="max_content_bytes_per_page"):
        Limits(max_content_bytes_per_page=value)


# --- No filter, empty filter list, zero and huge bounds -----------------------


def test_no_filter_counts_raw_decrypted_length():
    content = PATH_OPS * 4
    size = len(content)
    data = page_pdf(stream(content))
    with read_page(data, size) as document:
        assert pdfacts.paths(document, 0) is not None
    with pytest.raises(LimitExceededError) as raised:
        read_page(data, size - 1)
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_content_bytes_per_page",
        size - 1,
        size,
    )
    expect_exceeded(data, 3)


def test_empty_filter_list_is_no_filter():
    content = PATH_OPS * 3
    size = len(content)
    data = page_pdf(stream(content, b"/Filter []"))
    with read_page(data, size):
        pass
    expect_exceeded(data, size - 5)


def test_zero_bound_reads_empty_content_and_refuses_one_byte():
    empty = page_pdf(stream(b""))
    with pdfacts.open(empty, limits=Limits(max_content_bytes_per_page=0)) as document:
        assert document.pages[0].index == 0
        assert pdfacts.glyphs(document, 0) == ()
    one = page_pdf(stream(b" "))
    expect_exceeded(one, 0)


@pytest.mark.parametrize("bound", [sys.maxsize, 2**128])
def test_huge_bounds_are_clamped_and_pass(bound):
    payload = b"q Q\n" * 5000
    data = page_pdf(flate_stream(payload))
    with read_page(data, bound) as document:
        assert pdfacts.paths(document, 0) is not None


# --- Flate, pieces, at-limit read --------------------------------------------


def test_flate_alone_counts_inflated_bytes():
    payload = b"q Q\n" * 10_000  # 40,000 bytes inflated, tiny compressed
    size = len(payload)
    data = page_pdf(flate_stream(payload))
    assert len(data) < size // 10
    with read_page(data, size) as document:
        assert pdfacts.paths(document, 0) is not None
    expect_exceeded(data, 1000)
    expect_exceeded(data, size - 1)


def test_file_exactly_at_limit_is_read_by_every_reader_without_warnings():
    text_and_path = b"BT /F1 12 Tf (Hi) Tj ET " + PATH_OPS
    size = 600
    ops = pad_to(text_and_path, size)
    assert len(ops) == size
    data = page_pdf(flate_stream(ops), font=True)
    limits = Limits(max_content_bytes_per_page=size, max_forms_per_page=10)
    with pdfacts.open(data, limits=limits) as document:
        assert [page.index for page in document.pages] == [0]
        assert document.pages[0].index == 0
        v1 = pdfacts.glyphs(document, 0)
        v2 = pdfacts.glyphs(document, 0, pdfacts.TextRules.V2)
        assert (
            isinstance(v1, tuple) and "".join(g.text for g in v1 if isinstance(g.text, str)) == "Hi"
        )
        assert isinstance(v2, tuple) and len(v2) == len(v1)
        drawn = pdfacts.paths(document, 0)
        assert isinstance(drawn, tuple) and len(drawn) == 1
        assert pdfacts.images(document, 0) == ()
        assert pdfacts.widgets(document, 0) == ()
        assert isinstance(pdfacts.annotations(document, 0), tuple)
        bitmap = document.pages[0].render(0.5)
        assert (bitmap.width, bitmap.height) == (200, 150)
        assert document.warnings == ()
    expect_exceeded(data, size - 1)


# --- ASCIIHex and ASCII85 alone and in lists ---------------------------------


def test_asciihex_alone():
    payload = PATH_OPS * 3
    hexed = base64.b16encode(payload)
    grouped = b" ".join(hexed[i : i + 4] for i in range(0, len(hexed), 4))
    encoded = grouped + b">\nignored after end"
    size = len(payload)
    data = page_pdf(stream(encoded, b"/Filter /ASCIIHexDecode"))
    with read_page(data, size) as document:
        drawn = pdfacts.paths(document, 0)
        assert isinstance(drawn, tuple) and len(drawn) == 3
    expect_exceeded(data, size - 4)


def test_asciihex_odd_last_nibble_counts_padded_byte():
    # Odd number of hex digits: '25' then '0' -> 0x25, 0x00 = b"%\x00" (comment then NUL).
    data = page_pdf(stream(b"250", b"/Filter /ASCIIHexDecode"))
    with read_page(data, 2):
        pass
    expect_exceeded(data, 1)


def test_ascii85_alone_with_and_without_eod():
    payload = PATH_OPS * 5
    size = len(payload)
    plain85 = base64.a85encode(payload, adobe=False)
    wrapped = plain85[:10] + b"\n" + plain85[10:] + b"~>"
    for encoded in (plain85, plain85 + b"~>", wrapped):
        data = page_pdf(stream(encoded, b"/Filter /ASCII85Decode"))
        with read_page(data, size) as document:
            drawn = pdfacts.paths(document, 0)
            assert isinstance(drawn, tuple) and len(drawn) == 5
        expect_exceeded(data, size - 3)


def test_ascii_then_flate_lists():
    payload = b"1 0 0 1 0 0 cm " + PATH_OPS * 10
    size = len(payload)
    compressed = zlib.compress(payload)
    cases = [
        (b"/Filter [/ASCIIHexDecode /FlateDecode]", base64.b16encode(compressed)),
        (b"/Filter [/ASCII85Decode /FlateDecode]", base64.a85encode(compressed, adobe=False)),
        (b"/Filter [/ASCIIHexDecode /FlateDecode]", base64.b16encode(compressed) + b">"),
        (
            b"/Filter [/ASCII85Decode /ASCIIHexDecode /FlateDecode]",
            base64.a85encode(base64.b16encode(compressed), adobe=False),
        ),
    ]
    for entries, encoded in cases:
        data = page_pdf(stream(encoded, entries))
        with read_page(data, size) as document:
            drawn = pdfacts.paths(document, 0)
            assert isinstance(drawn, tuple) and len(drawn) == 10
        expect_exceeded(data, size - 6)


@pytest.mark.parametrize(
    "entries, encode",
    [
        (
            b"/Filter [/ASCIIHexDecode /ASCII85Decode]",
            lambda p: base64.b16encode(base64.a85encode(p, adobe=False)),
        ),
        (
            b"/Filter [/ASCII85Decode /ASCIIHexDecode]",
            lambda p: base64.a85encode(base64.b16encode(p), adobe=False),
        ),
    ],
)
def test_ascii_filters_together_without_flate(entries, encode):
    payload = b"0 0 m 20 0 l S\n" * 4
    encoded = encode(payload)
    size = len(payload)
    data = page_pdf(stream(encoded, entries))
    with read_page(data, size) as document:
        drawn = pdfacts.paths(document, 0)
        assert isinstance(drawn, tuple) and len(drawn) == 4
    expect_exceeded(data, size - 2)


@pytest.mark.parametrize(
    "entries",
    [
        b"/Filter [/FlateDecode /ASCII85Decode]",
        b"/Filter [/FlateDecode /ASCIIHexDecode]",
        b"/Filter [/FlateDecode /FlateDecode]",
        b"/Filter [/LZWDecode]",
        b"/Filter /LZWDecode",
        b"/Filter /RunLengthDecode",
        b"/Filter /DCTDecode",
        b"/Filter /CCITTFaxDecode",
        b"/Filter /JBIG2Decode",
        b"/Filter /JPXDecode",
        b"/Filter /Crypt",
        b"/Filter /NoSuchFilter",
        b"/Filter 42",
        b"/Filter [/FlateDecode 7]",
        b"/Filter [/FlateDecode /LZWDecode]",
    ],
)
def test_other_filters_and_lists_are_undetermined(entries):
    # Raw bytes tiny, bound generous: refusal is undetermined, never a size guess.
    data = page_pdf(stream(b"some encoded bytes", entries))
    expect_unchecked(data, 100_000)


def test_unsupported_filter_in_contents_array_is_undetermined_not_decoded_by_qpdf():
    good = flate_stream(PATH_OPS * 10)
    bad = stream(b"raw", b"/Filter /LZWDecode")
    data = page_pdf(None, objects={5: good, 6: bad}, contents_ref=b"[ 6 0 R 5 0 R ]")
    expect_unchecked(data, 100_000)


def test_stream_with_external_file_data_is_undetermined():
    data = page_pdf(stream(PATH_OPS, b"/F (other-file.bin)"))
    expect_unchecked(data, 100_000)


def test_indirect_filter_name_and_array():
    payload = PATH_OPS * 6
    size = len(payload)
    named = page_pdf(
        stream(zlib.compress(payload), b"/Filter 71 0 R"),
        objects={71: b"/FlateDecode"},
    )
    with read_page(named, size):
        pass
    expect_exceeded(named, size - 1)
    array = page_pdf(
        stream(base64.b16encode(zlib.compress(payload)), b"/Filter 71 0 R"),
        objects={71: b"[/ASCIIHexDecode /FlateDecode]"},
    )
    with read_page(array, size):
        pass
    expect_exceeded(array, size - 1)


# --- Predictor ---------------------------------------------------------------


def png_up_encode(rows: list[bytes]) -> bytes:
    out = bytearray()
    previous = bytes(len(rows[0]))
    for row in rows:
        assert len(row) == len(previous)
        out.append(2)
        out += bytes((byte - old) & 0xFF for byte, old in zip(row, previous, strict=True))
        previous = row
    return bytes(out)


def test_predictor_counts_bytes_before_predictor():
    columns, count = 16, 7
    rows = [pad_to(b"0 0 m 8 0 l S\n", columns) for _ in range(count)]
    encoded_before_predictor = png_up_encode(rows)
    pre_size = count * (columns + 1)
    assert len(encoded_before_predictor) == pre_size
    assert pre_size > len(b"".join(rows))
    entries = (
        b"/Filter /FlateDecode /DecodeParms << /Predictor 12 /Colors 1"
        b" /BitsPerComponent 8 /Columns 16 >>"
    )
    data = page_pdf(stream(zlib.compress(encoded_before_predictor), entries))
    with read_page(data, pre_size) as document:
        drawn = pdfacts.paths(document, 0)
        assert isinstance(drawn, tuple) and len(drawn) == count
        assert document.warnings == ()
    expect_exceeded(data, pre_size - 5)


# --- Damaged Flate -----------------------------------------------------------


def test_damaged_flate_within_bound_is_undetermined():
    payload = b"0 0 m 10 0 l S\n" * 20
    compressed = zlib.compress(payload)
    wrong_header = b"\x00\x00" + compressed[2:]
    missing_end = compressed[:-5]
    truncated_midway = compressed[: len(compressed) // 2]
    after_end_one_byte = compressed + b"\x00"
    after_end_stream = compressed + zlib.compress(b"second stream")
    for raw in (wrong_header, missing_end, truncated_midway, after_end_one_byte, after_end_stream):
        data = page_pdf(stream(raw, b"/Filter /FlateDecode"))
        expect_unchecked(data, 10_000)


def test_damaged_flate_at_exact_bound_is_undetermined_because_bound_not_passed():
    payload = PATH_OPS * 4
    size = len(payload)
    data = page_pdf(stream(zlib.compress(payload) + b"extra", b"/Filter /FlateDecode"))
    # Exactly `size` bytes were produced: at bound == size the bound was not passed.
    expect_unchecked(data, size)


def two_stored_blocks_second_bad() -> bytes:
    """Zlib stream of two stored deflate blocks: 400 good bytes in block 1, then
    block 2 with LEN 5 and NLEN 0 (not its complement), so zlib fails after block 1."""
    first = b"A" * 400
    header1 = b"\x00" + (400).to_bytes(2, "little") + (0xFFFF - 400).to_bytes(2, "little")
    block2 = b"\x01\x05\x00\x00\x00" + b"BBBBB"
    return b"\x78\x01" + header1 + first + block2


def test_damaged_flate_after_bound_passed_is_limit_exceeded():
    payload = b"A" * 50_000
    compressed = zlib.compress(payload)
    two_blocks = two_stored_blocks_second_bad()
    for raw in (compressed + b"trailer garbage", compressed[:-6], two_blocks):
        data = page_pdf(stream(raw, b"/Filter /FlateDecode"))
        expect_exceeded(data, 100)


def test_stored_block_bad_length_after_some_output_below_bound_is_undetermined():
    # The first 400 stored bytes decode cleanly and stay under the 600 bound;
    # block 2 then fails its length check before the bound is passed.
    data = page_pdf(stream(two_stored_blocks_second_bad(), b"/Filter /FlateDecode"))
    expect_unchecked(data, 600)


def test_stored_block_bad_length_at_start_is_undetermined():
    payload = bytes((i * 37 + 11) % 251 for i in range(4_000))
    compressed = bytearray(zlib.compress(payload, level=0))
    compressed[5] ^= 0xFF  # NLEN of the first stored block
    data = page_pdf(stream(bytes(compressed), b"/Filter /FlateDecode"))
    expect_unchecked(data, 10_000)


# --- Sum of streams, forms drawn repeatedly, self-drawing --------------------


def test_several_streams_sum_passes_while_each_alone_fits():
    part = pad_to(PATH_OPS, 100)
    data = page_pdf(
        None,
        objects={5: stream(part), 6: stream(part), 7: stream(part)},
        contents_ref=b"[ 5 0 R 6 0 R 7 0 R ]",
    )
    with read_page(data, 300) as document:
        assert pdfacts.paths(document, 0) is not None
    # Each part (100) is below 250, the sum (300) passes it.
    expect_exceeded(data, 250)
    expect_exceeded(data, 299)


def test_page_content_and_form_drawn_twice():
    form_payload = pad_to(PATH_OPS, 200)
    page_ops = b"/Fx Do /Fx Do"
    resources = b"<< /XObject << /Fx 10 0 R >> >>"
    data = page_pdf(stream(page_ops), resources, {10: flate_form(form_payload)})
    one_draw = len(page_ops) + len(form_payload)
    two_draws = len(page_ops) + 2 * len(form_payload)
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=two_draws)) as document:
        page = document.pages[0]
        assert page.index == 0
        drawn = pdfacts.paths(document, 0)
        assert isinstance(drawn, tuple) and len(drawn) == 2
    expect_exceeded(data, one_draw)
    expect_exceeded(data, one_draw + 10)


def test_form_drawn_10000_times_is_inflated_once_and_counted_each_draw(monkeypatch):
    form_payload = b"q Q\n"
    page_ops = b"/Fx Do\n" * 10_000
    resources = b"<< /XObject << /Fx 10 0 R >> >>"
    data = page_pdf(stream(page_ops), resources, {10: flate_form(form_payload)})
    total = len(page_ops) + 10_000 * len(form_payload)
    spy = CountingZlib()
    with monkeypatch.context() as patch:
        patch.setattr(qpdf_module, "zlib", spy)
        with pdfacts.open(data) as document:
            found = document._qpdf.parsed_content(0, None, 2**128)
    assert spy.made == 1
    assert found.detail is None and found.exceeded is None
    assert found.forms == 10_000
    assert found.content_bytes == total
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=total)) as document:
        assert document.pages[0].index == 0


def test_self_drawing_forms_terminate_and_count_levels():
    ops_once = b"/Fx Do"
    data_once = page_pdf(
        stream(b"/Fx Do"), b"<< /XObject << /Fx 10 0 R >> >>", {10: flate_form(ops_once)}
    )
    with pdfacts.open(data_once) as document:
        walk = document._qpdf.parsed_content(0, None, 10**9)
        # 40 levels are parsed below the page's content; level 41 is counted, not parsed.
        assert walk.detail is None and walk.exceeded is None
        assert walk.content_bytes == len(b"/Fx Do") + 40 * len(ops_once)
        assert walk.forms == document._qpdf.parsed_streams(0)

    self_twice_ops = b"/Fx Do /Fx Do %" + b"y" * 25
    assert len(self_twice_ops) == 40
    data_twice = page_pdf(
        stream(b"/Fx Do"), b"<< /XObject << /Fx 10 0 R >> >>", {10: form(self_twice_ops)}
    )
    with pdfacts.open(data_twice) as document:
        # Huge bound: finishes without enumerating 2^41 nodes and does not raise form count.
        walk = document._qpdf.parsed_content(0, None, 2**128)
        assert walk.detail is None and walk.exceeded is None
        assert walk.forms == (1 << 41) - 1
        expected = len(b"/Fx Do") + len(self_twice_ops) * sum(2**k for k in range(40))
        assert walk.content_bytes == expected
        assert walk.forms > 10**12
    # Public path with a small byte bound refuses before PDFium loads the page.
    expect_exceeded(data_twice, 500)


# --- Patterns, soft masks, Type 3, appearances -------------------------------


def test_tiling_pattern_used_twice_counted_once():
    pattern_payload = pad_to(PATH_OPS, 60)
    pattern_entries = (
        b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1"
        b" /BBox [0 0 10 10] /XStep 10 /YStep 10 /Filter /FlateDecode"
    )
    pattern_obj = stream(zlib.compress(pattern_payload), pattern_entries)
    page_ops = b"/Pattern cs /P1 scn 0 0 10 10 re f\n" * 2
    data = page_pdf(stream(page_ops), b"<< /Pattern << /P1 61 0 R >> >>", {61: pattern_obj})
    total = len(page_ops) + len(pattern_payload)
    with pdfacts.open(data) as document:
        walk = document._qpdf.parsed_content(0, None, 10**9)
        assert walk.detail is None and walk.exceeded is None
        assert walk.content_bytes == total
    with read_page(data, total) as document:
        assert document.pages[0].render(0.2) is not None
    expect_exceeded(data, len(page_ops))


def test_unused_pattern_is_not_counted():
    pattern_payload = b"x" * 500
    pattern_obj = stream(pattern_payload, b"/Type /Pattern /PatternType 1 /BBox [0 0 10 10]")
    ops = PATH_OPS
    data = page_pdf(stream(ops), b"<< /Pattern << /P1 61 0 R >> >>", {61: pattern_obj})
    with read_page(data, len(ops)):
        pass


def test_soft_mask_counted_once():
    mask_payload = pad_to(PATH_OPS, 70)
    resources = b"<< /ExtGState << /G1 << /SMask << /S /Luminosity /G 64 0 R >> >> >> >>"
    entries = (
        b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
        b" /Group << /S /Transparency /CS /DeviceGray >> /Filter /FlateDecode"
    )
    mask_group = stream(zlib.compress(mask_payload), entries)
    page_ops = b"/G1 gs /G1 gs " + PATH_OPS
    data = page_pdf(stream(page_ops), resources, {64: mask_group})
    total = len(page_ops) + len(mask_payload)
    with pdfacts.open(data) as document:
        walk = document._qpdf.parsed_content(0, None, 10**9)
        assert walk.detail is None and walk.content_bytes == total
    with read_page(data, total):
        pass
    expect_exceeded(data, len(page_ops))


def test_type3_glyph_procs_counted_once():
    proc_a = pad_to(PATH_OPS, 30)
    proc_b = pad_to(b"0 0 m 4 4 l S\n", 40)
    font_dict = (
        b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 100 100]"
        b" /FontMatrix [0.01 0 0 0.01 0 0]"
        b" /CharProcs << /a 62 0 R /b 63 0 R >>"
        b" /Encoding << /Differences [97 /a /b] >>"
        b" /FirstChar 97 /LastChar 98 /Widths [100 100]"
        b" /Resources << >> >>"
    )
    resources = b"<< /Font << /F3 61 0 R >> >>"
    ops = b"BT /F3 10 Tf (ab) Tj (ab) Tj ET"
    objects = {61: font_dict, 62: form(proc_a), 63: form(proc_b)}
    data = page_pdf(stream(ops), resources, objects)
    total = len(ops) + len(proc_a) + len(proc_b)
    with pdfacts.open(data) as document:
        walk = document._qpdf.parsed_content(0, None, 10**9)
        assert walk.detail is None and walk.content_bytes == total
    expect_exceeded(data, len(ops) + len(proc_a))


def test_shared_appearance_counted_per_annotation_inflated_once(monkeypatch):
    appearance_payload = pad_to(PATH_OPS, 90)
    appearance = flate_form(appearance_payload)
    annot = b"<< /Type /Annot /Subtype /Square /Rect [0 0 10 10] /AP << /N 60 0 R >> >>"
    data = page_pdf(
        stream(b""),
        b"<< >>",
        {60: appearance, 61: annot, 62: annot},
        annots=b"[61 0 R 62 0 R]",
    )
    spy = CountingZlib()
    with monkeypatch.context() as patch:
        patch.setattr(qpdf_module, "zlib", spy)
        with pdfacts.open(data) as document:
            walk = document._qpdf.parsed_content(0, None, 10**9)
    assert spy.made == 1
    assert walk.detail is None
    # One normal appearance per annotation, also when two share one stream.
    assert walk.content_bytes == 2 * len(appearance_payload)
    with read_page(data, 2 * len(appearance_payload)):
        pass
    expect_exceeded(data, len(appearance_payload))


# --- Both limits together ----------------------------------------------------


def test_both_limits_form_limit_first_and_byte_limit_first():
    form_payload = pad_to(PATH_OPS, 100)
    page_ops = b"/Fx Do " * 20
    resources = b"<< /XObject << /Fx 10 0 R >> >>"
    data = page_pdf(stream(page_ops), resources, {10: form(form_payload)})

    forms_first = Limits(max_forms_per_page=3, max_content_bytes_per_page=10_000)
    with pdfacts.open(data, limits=forms_first) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.limit == "max_forms_per_page"
    assert raised.value.allowed == 3

    byte_limit = len(page_ops) + 2 * 100
    bytes_first = Limits(max_forms_per_page=100, max_content_bytes_per_page=byte_limit)
    with pdfacts.open(data, limits=bytes_first) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.limit == "max_content_bytes_per_page"
    assert (raised.value.allowed, raised.value.found) == (byte_limit, byte_limit + 1)


def test_whichever_is_passed_first_in_walk_order():
    # Page content alone is 3000 bytes and draws 50 tiny forms: the byte budget
    # of 1000 is passed on the page's own content before any form is visited.
    big_ops = comment_pad(2995) + b"\n" + b"/Fx Do\n" * 50
    small_form = form(b"q Q")
    data = page_pdf(stream(big_ops), b"<< /XObject << /Fx 10 0 R >> >>", {10: small_form})
    limits = Limits(max_forms_per_page=2, max_content_bytes_per_page=1000)
    with pdfacts.open(data, limits=limits) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.limit == "max_content_bytes_per_page"

    # Eight draws of tiny forms: forms budget 3 passed well before a byte budget of 1,000,000.
    eight = page_pdf(stream(b"/Fx Do " * 8), b"<< /XObject << /Fx 10 0 R >> >>", {10: small_form})
    limits = Limits(max_forms_per_page=3, max_content_bytes_per_page=1_000_000)
    with pdfacts.open(eight, limits=limits) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.limit == "max_forms_per_page"


def test_only_content_limit_set_form_count_never_raises():
    # Chain of 30 forms each drawing the next twice: 2^30 - 1 forms, small sizes.
    objects: dict[int, bytes] = {}
    count = 30
    leaf = b"q Q"
    for i in range(count):
        number = 20 + i
        if i == count - 1:
            objects[number] = form(leaf)
        else:
            res = b"<< /XObject << /Fx %d 0 R >> >>" % (number + 1)
            objects[number] = form(b"/Fx Do /Fx Do", res)
    data = page_pdf(stream(b"/Fx Do"), b"<< /XObject << /Fx 20 0 R >> >>", objects)
    with pdfacts.open(data) as document:
        walk = document._qpdf.parsed_content(0, None, 2**128)
    # Independent bottom-up byte sum of the chain from its construction sizes.
    level_bytes = len(leaf)
    for _ in range(count - 1):
        level_bytes = len(b"/Fx Do /Fx Do") + 2 * level_bytes
    assert walk.detail is None and walk.exceeded is None
    assert walk.forms == (1 << count) - 1
    assert walk.content_bytes == len(b"/Fx Do") + level_bytes

    # Public API: only content limit set, modest form count, page is read.
    modest = page_pdf(
        stream(b"/Fx Do " * 50), b"<< /XObject << /Fx 10 0 R >> >>", {10: form(b"q Q")}
    )
    with pdfacts.open(modest, limits=Limits(max_content_bytes_per_page=1_000)) as document:
        assert document.pages[0].index == 0

    # max_forms_per_page alone still raises with exact found count.
    with pdfacts.open(modest, limits=Limits(max_forms_per_page=10)) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert (raised.value.limit, raised.value.allowed, raised.value.found) == (
        "max_forms_per_page",
        10,
        50,
    )


# --- Encrypted files ---------------------------------------------------------


@pytest.mark.parametrize("aes", [True, False])
def test_encrypted_file_raw_decrypted_sizes(aes):
    plain_part = PATH_OPS * 3
    flate_part = b"q Q\n" * 50
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents [5 0 R 6 0 R] >>"
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
            4: page,
            5: stream(plain_part),
            6: flate_stream(flate_part),
        },
        1,
    )
    encrypted = encrypt(
        data,
        user="secret",
        owner="owner",
        R=4,
        aes=aes,
        metadata=aes,
        compress=False,
    )
    total = len(plain_part) + len(flate_part)
    with pdfacts.open(
        encrypted, password="secret", limits=Limits(max_content_bytes_per_page=total)
    ) as document:
        assert document.pages[0].index == 0
    with pdfacts.open(
        encrypted, password="secret", limits=Limits(max_content_bytes_per_page=total - 10)
    ) as document:
        with pytest.raises(LimitExceededError) as raised:
            document.pages[0]
    assert raised.value.limit == "max_content_bytes_per_page"
    assert raised.value.found == total - 9


# --- Limit unset: no decoding, no walk, warnings as without it ---------------


def test_without_limit_nothing_decoded_or_walked(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("walk ran without the limit")

    monkeypatch.setattr(QpdfDocument, "parsed_streams", forbidden)
    monkeypatch.setattr(QpdfDocument, "parsed_content", forbidden)
    monkeypatch.setattr(qpdf_module._Filters, "names", forbidden)

    content = b"BT /F1 12 Tf (Hi) Tj ET\n"
    data = page_pdf(stream(content), font=True)
    for limits in (
        None,
        Limits(),
        Limits(max_forms_per_page=None, max_content_bytes_per_page=None),
    ):
        with pdfacts.open(data, limits=limits) as document:
            assert document.pages[0].index == 0
            assert pdfacts.glyphs(document, 0) != ()
            document.pages[0].render(0.2)


def test_warnings_unchanged_on_warning_free_file_with_and_without_limit():
    ops = PATH_OPS * 3
    data = page_pdf(flate_stream(ops))
    with pdfacts.open(data) as plain:
        assert pdfacts.paths(plain, 0) is not None
        plain_warnings = plain.warnings
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=len(ops))) as bounded:
        assert pdfacts.paths(bounded, 0) is not None
        assert bounded.warnings == plain_warnings


# --- Child process memory tests (the two files of the issue) -----------------

MEMORY_CHILD = r"""
import os
import resource
import sys
import threading
import time

import pdfacts
from pdfacts import LimitExceededError, Limits

CAP = 1536 * 1024 * 1024
UNIT = 1 if sys.platform == "darwin" else 1024


def rss():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * UNIT


def watch():
    while True:
        if rss() > CAP:
            os._exit(70)
        time.sleep(0.01)


try:
    resource.setrlimit(resource.RLIMIT_AS, (CAP, CAP))
except (ValueError, OSError):
    pass
threading.Thread(target=watch, daemon=True).start()

bound = int(sys.argv[1])
data = sys.stdin.buffer.read()
start = time.monotonic()
after_open = 0
try:
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=bound)) as document:
        after_open = rss()
        document.pages[0]
        pdfacts.glyphs(document, 0)
except LimitExceededError as error:
    print(
        "refused",
        rss(),
        after_open,
        int((time.monotonic() - start) * 1000),
        error.limit,
        error.allowed,
        error.found,
    )
else:
    print("not-refused", rss(), 0, 0, "", 0, 0)
"""


@pytest.mark.parametrize("kind", ["numbers", "array"])
def test_issue_bombs_refused_in_child_below_100_mib(kind):
    bound = 65_536
    if kind == "numbers":
        raw = b"1 " * 4_000_000
    else:
        raw = b"[ " + b"0 " * 4_000_000 + b"]"
    assert len(raw) >= 8_000_000
    data = page_pdf(flate_stream(raw))
    assert len(data) < 20_000  # a small file on disk (about 8 KB)
    child = subprocess.run(
        [sys.executable, "-c", MEMORY_CHILD, str(bound)],
        input=data,
        capture_output=True,
        timeout=60,
    )
    assert child.returncode == 0, child.stderr.decode(errors="replace")
    fields = child.stdout.decode().split()
    assert fields[0] == "refused", fields
    peak, after_open, ms = int(fields[1]), int(fields[2]), int(fields[3])
    limit, allowed, found = fields[4], int(fields[5]), int(fields[6])
    assert limit == "max_content_bytes_per_page"
    assert (allowed, found) == (bound, bound + 1)
    assert peak < 100 * 1024 * 1024
    assert peak - after_open < 32 * 1024 * 1024
    assert ms < 10_000


# --- Unchecked at open() and other guarded entries ----------------------------


def test_open_refused_with_limit_unchecked_when_qpdf_cannot_open():
    clean = page_pdf(stream(PATH_OPS))
    junk_prefixed = b"x" * 1024 + clean
    with pytest.raises(LimitUncheckedError) as raised:
        pdfacts.open(junk_prefixed, limits=Limits(max_content_bytes_per_page=500))
    assert raised.value.limit == "max_content_bytes_per_page"
    assert raised.value.allowed == 500
    assert raised.value.reason.reason is UnknownReason.UNREADABLE
    with pdfacts.open(junk_prefixed) as document:
        assert document.pages[0].index == 0


def test_changed_page_tree_is_unchecked_with_only_byte_limit():
    kid = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 9 0 R >>"
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [4 0 R %s] /Count 2 >>" % kid,
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 9 0 R >>",
            9: stream(PATH_OPS),
        },
        1,
    )
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=10_000)) as document:
        with pytest.raises(LimitUncheckedError) as raised:
            document.pages[0]
    assert raised.value.limit == "max_content_bytes_per_page"
    assert raised.value.allowed == 10_000
    assert raised.value.reason.reason is UnknownReason.UNREADABLE


@pytest.mark.parametrize("reader", ["glyphs", "v2", "paths", "widgets", "annotations", "page"])
def test_page_features_refuse_over_byte_limit(reader):
    ops = PATH_OPS * 50  # 750 decoded bytes, bound set to 100
    data = page_pdf(stream(ops))
    with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=100)) as document:
        with pytest.raises(LimitExceededError) as raised:
            if reader == "glyphs":
                pdfacts.glyphs(document, 0)
            elif reader == "v2":
                pdfacts.glyphs(document, 0, pdfacts.TextRules.V2)
            elif reader == "paths":
                pdfacts.paths(document, 0)
            elif reader == "widgets":
                pdfacts.widgets(document, 0)
            elif reader == "annotations":
                pdfacts.annotations(document, 0)
            else:
                document.pages[0]
        assert raised.value.limit == "max_content_bytes_per_page"
        assert raised.value.found == 101


def test_appearance_states_dictionary_counts_all_streams():
    on_data = pad_to(PATH_OPS, 50)
    off_data = pad_to(b"q Q\n", 40)
    ap = b"<< /N << /On 60 0 R /Off 61 0 R >> >>"
    annot = b"<< /Type /Annot /Subtype /Square /Rect [0 0 10 10] /AP " + ap + b" >>"
    data = page_pdf(
        None, objects={60: form(on_data), 61: form(off_data), 62: annot}, annots=b"[62 0 R]"
    )
    expected = len(on_data) + len(off_data)  # page content is empty (0 bytes)
    with pdfacts.open(data) as document:
        walk = document._qpdf.parsed_content(0, None, 10**9)
        assert walk.detail is None and walk.exceeded is None
        assert walk.content_bytes == expected
    with read_page(data, expected):
        pass
    expect_exceeded(data, expected - 5)


def test_shared_form_dag_matches_plain_recursive_oracle():
    draws = {
        10: ((11, 2), (12, 1)),
        11: ((13, 2), (14, 1)),
        12: ((14, 2), (15, 1)),
        13: ((15, 3),),
        14: ((15, 2),),
        15: (),
    }
    payloads: dict[int, bytes] = {}
    objects: dict[int, bytes] = {}
    for obj, children in draws.items():
        ops = b"".join((b"/K%d Do " % k) * times for k, (_, times) in enumerate(children))
        content = pad_to(ops, 40 + 17 * obj)
        payloads[obj] = content
        xobj = b" ".join(b"/K%d %d 0 R" % (k, child) for k, (child, _) in enumerate(children))
        res = b"<< /XObject << " + xobj + b" >> >>" if children else b""
        if obj % 2 == 0:
            objects[obj] = form(zlib.compress(content), res, b"/Filter /FlateDecode")
        else:
            objects[obj] = form(content, res)
    page_ops = b"/K0 Do /K0 Do /K1 Do\n"
    resources = b"<< /XObject << /K0 10 0 R /K1 11 0 R >> >>"
    data = page_pdf(stream(page_ops), resources, objects)

    # Plain non-memoized oracle straight from `draws` and `payloads`. The page's
    # own content is not a form, so its root sums only children for `forms`.
    def visit(entry, depth):
        if depth > 40:
            return 1, 0
        forms = 1
        size = len(entry["bytes"])
        for child_entry, times in entry["kids"]:
            for _ in range(times):
                f, b = visit(child_entry, depth + 1)
                forms += f
                size += b
        return forms, size

    def node(obj):
        return {"bytes": payloads[obj], "kids": [(node(c), t) for c, t in draws[obj]]}

    page_kids = [(node(10), 2), (node(11), 1)]
    oracle_forms = sum(visit(n, 1)[0] for n, times in page_kids for _ in range(times))
    oracle_bytes = len(page_ops) + sum(
        visit(n, 1)[1] for n, times in page_kids for _ in range(times)
    )

    with pdfacts.open(data) as document:
        walk = document._qpdf.parsed_content(0, None, 2**128)
        assert walk.detail is None and walk.exceeded is None
        assert walk.forms == oracle_forms == document._qpdf.parsed_streams(0)
        assert walk.content_bytes == oracle_bytes
    with read_page(data, oracle_bytes) as document:
        assert document.pages[0].index == 0
    expect_exceeded(data, oracle_bytes - 1)


def test_page_walk_runs_once_for_page_across_readers(monkeypatch):
    calls = []
    real = QpdfDocument.parsed_content

    def spy(self, index, max_forms, max_bytes):
        calls.append(index)
        return real(self, index, max_forms, max_bytes)

    with monkeypatch.context() as patch:
        patch.setattr(QpdfDocument, "parsed_content", spy)
        data = page_pdf(flate_stream(PATH_OPS * 4), font=True)
        with pdfacts.open(data, limits=Limits(max_content_bytes_per_page=10_000)) as document:
            document.pages[0]
            pdfacts.glyphs(document, 0)
            pdfacts.glyphs(document, 0, pdfacts.TextRules.V2)
            pdfacts.paths(document, 0)
            pdfacts.widgets(document, 0)
            document.pages[0].render(0.25)
    assert calls == [0]


def test_pattern_inside_form_drawn_twice_counts_pattern_once_form_twice():
    pattern_payload = pad_to(PATH_OPS, 60)
    pattern_obj = stream(
        pattern_payload,
        b"/Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1"
        b" /BBox [0 0 10 10] /XStep 10 /YStep 10",
    )
    child_form_payload = pad_to(b"q Q\n", 45)
    child_form = form(child_form_payload)
    # Form F uses pattern P and draws form G once.
    f_own = pad_to(b"/Pattern cs /P1 scn /K0 Do ", 50)
    f_res = b"<< /Pattern << /P1 62 0 R >> /XObject << /K0 63 0 R >> >>"
    form_f = form(f_own, f_res)
    page_ops = b"/Fx Do /Fx Do"
    resources = b"<< /XObject << /Fx 61 0 R >> >>"
    data = page_pdf(stream(page_ops), resources, {61: form_f, 62: pattern_obj, 63: child_form})
    expected = len(page_ops) + 2 * len(f_own) + 2 * len(child_form_payload) + len(pattern_payload)
    with pdfacts.open(data) as document:
        walk = document._qpdf.parsed_content(0, None, 2**128)
        assert walk.detail is None and walk.exceeded is None
        assert walk.content_bytes == expected
    with read_page(data, expected):
        pass
    expect_exceeded(data, expected - 20)


@pytest.mark.parametrize("line_end", [b"\n", b"\r", b"\r\n"])
@pytest.mark.parametrize("chunked", [False, True])
def test_one_line_end_after_flate_end_is_not_damage(line_end, chunked):
    count = 3
    if not chunked:
        payload = PATH_OPS * count
        compressed = zlib.compress(payload)
    else:
        # Comment lines of pseudo-random bytes without CR or LF: ~80,000 raw bytes,
        # stored by level=0 into a compressed stream larger than 64 KiB so the line
        # end lands in a later raw chunk after several inflate steps.
        lines = []
        seed = 7
        for _ in range(1200):
            row = bytearray(b"%")
            for _ in range(62):
                seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
                row.append(14 + seed % 240)
            lines.append(bytes(row) + b"\n")
        payload = b"".join(lines)
        compressed = zlib.compress(payload, level=0)
        assert len(compressed) > 70_000
    size = len(payload)
    data = page_pdf(stream(compressed + line_end, b"/Filter /FlateDecode"))
    with read_page(data, size) as document:
        assert document.pages[0].index == 0
        if not chunked:
            drawn = pdfacts.paths(document, 0)
            assert isinstance(drawn, tuple) and len(drawn) == count
    expect_exceeded(data, size - 5)


@pytest.mark.parametrize(
    "tail", [b"\x00", b" ", b"\n\n", b"\r\r", b"\r\n\n", b"\n\r", b"x", b"\r\nx"]
)
def test_other_bytes_after_flate_end_are_still_undetermined(tail):
    payload = PATH_OPS * 4
    compressed = zlib.compress(payload)
    data = page_pdf(stream(compressed + tail, b"/Filter /FlateDecode"))
    expect_unchecked(data, 10_000)
    expect_unchecked(data, len(payload))  # exact bound produced is still not "passed"
    expect_exceeded(data, len(payload) - 5)
