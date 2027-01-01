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
    """Pad to `total` bytes without introducing a long numeric run (#220)."""
    assert base.endswith(b" ") and total >= len(base) + 2
    return base + b"%" + b"x" * (total - len(base) - 2) + b"\n"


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


def _type3_font_with_procs(charprocs_entries: bytes, first: int, last: int, widths: bytes) -> bytes:
    return (
        b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 100 100] /FontMatrix [0.01 0 0 0.01 0 0]"
        b" /CharProcs << " + charprocs_entries + b" >>"
        b" /Encoding << /Differences ["
        + b" ".join(str(c).encode() for c in range(first, last + 1))
        + b"] >>"
        b" /FirstChar "
        + str(first).encode()
        + b" /LastChar "
        + str(last).encode()
        + b" /Widths ["
        + widths
        + b"] /Resources << >> >>"
    )


def test_type3_counts_257_times_largest_procedure(monkeypatch):
    # Amended decision: each Type 3 font reached counts 257 times its largest
    # procedure's decoded bytes, the rule max_forms_per_page uses for its count.
    p1 = padded(b"100 0 0 0 100 100 d1 0 0 10 10 re f ", 400)
    p2 = padded(b"100 0 0 0 100 100 d1 0 0 8 8 re f ", 550)
    font_obj = _type3_font_with_procs(b"/a 62 0 R /b 66 0 R", 97, 98, b"100 100")
    page_raw = b"0 0 10 10 re f"
    data = page_pdf(
        [page_raw],
        resources=b"<< /Font << /F1 63 0 R >> >>",
        objects={62: stream(p1), 66: stream(p2), 63: font_obj},
    )
    size = len(page_raw) + 257 * max(len(p1), len(p2))
    assert_passes(data, size)
    assert_bytes_exceeded(data, size - 1, monkeypatch)


def test_type3_one_stream_under_50_names_counts_257_not_50(monkeypatch):
    # One procedure stream named under 50 /CharProcs names: its bytes count as
    # 257 times the largest procedure (257 * S), not 50 * S as round 1 counted.
    proc_raw = padded(b"100 0 0 0 100 100 d1 0 0 10 10 re f ", 700)
    entries = b" ".join(b"/K%d 62 0 R" % i for i in range(50))
    widths = b" ".join(b"100" for _ in range(50))
    font_obj = _type3_font_with_procs(entries, 0, 49, widths)
    page_raw = b"0 0 10 10 re f"
    data = page_pdf(
        [page_raw],
        resources=b"<< /Font << /F1 63 0 R >> >>",
        objects={62: stream(proc_raw), 63: font_obj},
    )
    size = len(page_raw) + 257 * len(proc_raw)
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


def _pred_stream(inflated: bytes, predictor: int, columns: int, extra_parms: bytes = b"") -> bytes:
    parms = (
        b"/Predictor %d /Colors 1 /BitsPerComponent 8 /Columns %d" % (predictor, columns)
        + extra_parms
    )
    return stream(
        zlib.compress(inflated), b"/Filter /FlateDecode /DecodeParms << " + parms + b" >>"
    )


@pytest.mark.parametrize("predictor", [2, 10, 15], ids=["P2", "P10", "P15"])
@pytest.mark.parametrize("empty", [False, True], ids=["data", "empty-data"])
def test_predictor_above_1_is_undetermined(predictor, empty):
    # Amended decision (2026-12-25): /Predictor above 1 is undetermined, because
    # QPDF pads an incomplete last row to a whole row and allocates row buffers
    # of /Columns even for no data.
    inflated = b"" if empty else b"\x00" * 13
    part = _pred_stream(inflated, predictor, 200_000_000)
    data = page_pdf([part])
    assert_unchecked(data, limit=1_000)


@pytest.mark.parametrize("predictor", [2, 15], ids=["P2", "P15"])
def test_predictor_in_a_decodeparms_array_is_undetermined(predictor):
    # Review 240: the filter and its parameters written as arrays of one entry.
    parms = b"/Predictor %d /Colors 1 /BitsPerComponent 8 /Columns 200000000" % predictor
    part = stream(
        zlib.compress(b"\x00" * 13),
        b"/Filter [/FlateDecode] /DecodeParms [<< " + parms + b" >>]",
    )
    assert_unchecked(page_pdf([part]), limit=1_000)


_PRED_CHILD = r"""
import json
import os
import resource
import sys
import threading

CAP = 100 * 2**20
LIMIT = 1000
FACTOR = 1 if sys.platform == "darwin" else 1024
done = threading.Event()


def watch():
    while not done.is_set():
        if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR > CAP:
            os._exit(70)
        done.wait(0.01)


threading.Thread(target=watch, daemon=True).start()

import pdfacts
from pdfacts.backends import pdfium as pdfium_backend

pdfium_backend.PdfiumDocument._read_page = lambda *a, **k: (_ for _ in ()).throw(
    AssertionError("PDFium loaded the page")
)

data = sys.stdin.buffer.read()
outcomes = []
try:
    for kind in ("page", "paths"):
        with pdfacts.open(data, limits=pdfacts.Limits(max_content_bytes_per_page=LIMIT)) as doc:
            try:
                if kind == "paths":
                    pdfacts.paths(doc, 0)
                else:
                    doc.pages[0]
                outcomes.append({"kind": kind, "raised": None})
            except pdfacts.LimitUncheckedError as e:
                outcomes.append(
                    {"kind": kind, "raised": "LimitUncheckedError",
                     "limit": e.limit, "allowed": e.allowed}
                )
            except pdfacts.LimitExceededError as e:
                outcomes.append(
                    {"kind": kind, "raised": "LimitExceededError",
                     "limit": e.limit, "found": e.found}
                )
            except Exception as e:
                outcomes.append({"kind": kind, "raised": type(e).__name__})
finally:
    done.set()
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
print(json.dumps({"outcomes": outcomes, "peak_bytes": peak}))
"""


_SMALL_PARENT_R2 = (
    "import subprocess, sys; data = sys.stdin.buffer.read(); "
    "r = subprocess.run([sys.executable, '-c', sys.argv[1]], input=data, timeout=120); "
    "sys.exit(r.returncode)"
)


@pytest.mark.parametrize("predictor", [2, 10, 15], ids=["P2", "P10", "P15"])
@pytest.mark.parametrize("empty", [False, True], ids=["data", "empty-data"])
def test_predictor_refused_before_pdfium_loads_in_child_under_memory_bound(predictor, empty):
    inflated = b"" if empty else b"\x00" * 13
    data = page_pdf([_pred_stream(inflated, predictor, 200_000_000)])
    done = subprocess.run(
        [sys.executable, "-c", _SMALL_PARENT_R2, _PRED_CHILD],
        input=data,
        capture_output=True,
        timeout=180,
        check=True,
    )
    report = json.loads(done.stdout.decode().strip().splitlines()[-1])
    assert len(report["outcomes"]) == 2, report
    for out in report["outcomes"]:
        assert out["raised"] == "LimitUncheckedError", (predictor, empty, out)
        assert (out["limit"], out["allowed"]) == ("max_content_bytes_per_page", 1_000), out
    assert report["peak_bytes"] < 100 * 2**20, report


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


@pytest.mark.parametrize(
    "forms, name, allowed",
    [(None, "max_content_bytes_per_page", 10_000), (10, "max_forms_per_page", 10)],
    ids=["bytes-only", "both"],
)
def test_open_checks_file_wide_numeric_disagreement_before_the_byte_walk(forms, name, allowed):
    from test_tokens_read_otherwise import raw_long_detail

    # The file-wide rule includes numeric runs in comments (#220). Both
    # streams fit the budget, but only the first fits the 256-byte rule.
    limits = Limits(max_forms_per_page=forms, max_content_bytes_per_page=10_000)
    with pdfacts.open(page_pdf([b"%" + b"0" * 256 + b"\nq Q"]), limits=limits) as doc:
        doc.pages[0]
    with pytest.raises(LimitUncheckedError) as raised:
        pdfacts.open(page_pdf([b"%" + b"0" * 257 + b"\nq Q"]), limits=limits)
    assert (raised.value.limit, raised.value.allowed) == (name, allowed)
    assert raised.value.reason == Unknown(UnknownReason.ENGINES_DISAGREE, raw_long_detail(257))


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

    def counting(self, index, max_forms, max_bytes, check):
        calls.append((index, max_forms, max_bytes))
        return real(self, index, max_forms, max_bytes, check)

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

    def slow(self, index, max_forms, max_bytes, check):
        now[0] = 10.0
        return real(self, index, max_forms, max_bytes, check)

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


def test_type3_bomb_refused_in_child_before_pdfium_under_memory_bound():
    # One procedure stream of ~40 KB under 50 names: round-1 counted 50 * 40 KB
    # = 2 MB which fits in 2.1 MB; the amended rule counts 257 * 40 KB > 2.1 MB
    # and refuses before PDFium loads the page.
    proc_raw = padded(b"100 0 0 0 100 100 d1 0 0 10 10 re f ", 40_000)
    entries = b" ".join(b"/K%d 62 0 R" % i for i in range(50))
    widths = b" ".join(b"100" for _ in range(50))
    font_obj = _type3_font_with_procs(entries, 0, 49, widths)
    data = page_pdf(
        [flate_part(b"0 0 10 10 re f")],
        resources=b"<< /Font << /F1 63 0 R >> >>",
        objects={62: flate_part(proc_raw), 63: font_obj},
    )
    limit = 2_100_000
    old_counted = 50 * len(proc_raw)
    assert old_counted < limit < 257 * len(proc_raw)
    child = r"""
import json, os, resource, sys, threading
CAP = 100 * 2**20
FACTOR = 1 if sys.platform == "darwin" else 1024
done = threading.Event()
def watch():
    while not done.is_set():
        if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR > CAP:
            os._exit(70)
        done.wait(0.01)
threading.Thread(target=watch, daemon=True).start()
import pdfacts
from pdfacts.backends import pdfium as pdfium_backend
pdfium_backend.PdfiumDocument._read_page = lambda *a, **k: (_ for _ in ()).throw(
    AssertionError("PDFium loaded the page")
)
try:
    lim = pdfacts.Limits(max_content_bytes_per_page=int(sys.argv[1]))
    with pdfacts.open(sys.stdin.buffer.read(), limits=lim) as doc:
        try:
            doc.pages[0]
            out = {"raised": None}
        except pdfacts.LimitExceededError as e:
            out = {
                "raised": "LimitExceededError", "limit": e.limit,
                "allowed": e.allowed, "found": e.found,
            }
        except Exception as e:
            out = {"raised": type(e).__name__}
finally:
    done.set()
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
print(json.dumps({"out": out, "peak": peak}))
"""
    runner = (
        "import subprocess, sys; data = sys.stdin.buffer.read(); "
        "r = subprocess.run([sys.executable, '-c', sys.argv[1], sys.argv[2]], "
        "input=data, timeout=120); sys.exit(r.returncode)"
    )
    done = subprocess.run(
        [sys.executable, "-c", runner, child, str(limit)],
        input=data,
        capture_output=True,
        timeout=180,
        check=True,
    )
    report = json.loads(done.stdout.decode().strip().splitlines()[-1])
    out = report["out"]
    assert out["raised"] == "LimitExceededError", out
    assert out["limit"] == "max_content_bytes_per_page"
    assert (out["allowed"], out["found"]) == (limit, limit + 1)
    assert report["peak"] < 100 * 2**20, report


# --- Round 2: four mutation-coverage tests (review 235 test gaps) ------------------


def test_flate_inflated_output_pieces_capped_at_64_kib(monkeypatch):
    # Fails if the 64 KiB cap on output per piece is removed in _flate_size.
    import zlib as zlib_module

    calls = []
    real_decompressobj = zlib_module.decompressobj

    class WrappedInflater:
        def __init__(self, inner):
            self._inner = inner

        def decompress(self, data, max_length=0):
            out = (
                self._inner.decompress(data, max_length)
                if max_length
                else self._inner.decompress(data)
            )
            calls.append((max_length, len(out)))
            return out

        def __getattr__(self, name):
            return getattr(self._inner, name)

    monkeypatch.setattr(
        qpdf_backend.zlib,
        "decompressobj",
        lambda *a, **k: WrappedInflater(real_decompressobj(*a, **k)),
    )
    raw = b"%" + b"0" * 1_000_000 + b"\n0 0 4 4 re f "
    data = page_pdf([flate_part(raw)])
    assert_passes(data, len(raw))
    # At least ~1 MiB inflated through this inflater, in many pieces of <= 64 KiB.
    total_out = sum(n for _, n in calls)
    assert total_out >= 1_000_000, total_out
    assert len(calls) > 15, len(calls)
    assert all(1 <= max_len <= 65_536 for max_len, _ in calls), calls[:3]
    assert all(0 <= n <= 65_536 for _, n in calls), max(n for _, n in calls)


def test_form_size_taken_before_form_is_parsed(monkeypatch):
    # Fails if a form's content is parsed before its size is measured.
    parsed_objgens = []
    real_read = qpdf_backend._ParsedStreams._read

    def spying_read(self, owner, key):
        if owner.is_indirect:
            parsed_objgens.append(owner.objgen[0])
        return real_read(self, owner, key)

    monkeypatch.setattr(qpdf_backend._ParsedStreams, "_read", spying_read)

    # Direct large form: exceeds budget, must never reach _read.
    big_form_raw = padded(b"0 0 2 2 re f ", 20_000)
    data_direct = page_pdf(
        [b"/F Do"],
        resources=b"<< /XObject << /F 10 0 R >> >>",
        objects={10: stream(big_form_raw, b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]")},
    )
    parsed_objgens.clear()
    assert_bytes_exceeded(data_direct, 10_000)
    assert 10 not in parsed_objgens, parsed_objgens

    # Nested: outer form 10 (small) draws inner form 11 (large). Outer is sized
    # and parsed, inner must be sized before parse and refused before _read(11).
    inner_big = padded(b"0 0 2 2 re f ", 20_000)
    outer_small = b"/B Do "
    data_nested = page_pdf(
        [b"/A Do"],
        resources=b"<< /XObject << /A 10 0 R >> >>",
        objects={
            10: stream(
                outer_small,
                b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
                b" /Resources << /XObject << /B 11 0 R >> >>",
            ),
            11: stream(inner_big, b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"),
        },
    )
    page_len = len(b"/A Do")
    outer_size = page_len + len(outer_small)
    parsed_objgens.clear()
    # Limit fits page + outer form but is below inner form size.
    limit = outer_size + len(inner_big) // 2
    assert limit > outer_size and limit < outer_size + len(inner_big)
    assert_bytes_exceeded(data_nested, limit)
    assert 11 not in parsed_objgens, parsed_objgens


def test_nested_form_bytes_counted_on_every_draw_of_outer_form(monkeypatch):
    # Fails if drawing an outer form a second time forgets its nested form's bytes.
    inner_raw = padded(b"0 0 4 4 re f ", 800)
    outer_raw = padded(b"/B Do ", 300)
    page_raw = b"1 0 0 1 0 0 cm /A Do 1 0 0 1 20 0 cm /A Do "
    data = page_pdf(
        [page_raw],
        resources=b"<< /XObject << /A 10 0 R >> >>",
        objects={
            10: stream(
                outer_raw,
                b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
                b" /Resources << /XObject << /B 11 0 R >> >>",
            ),
            11: stream(inner_raw, b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"),
        },
    )
    size = len(page_raw) + 2 * (len(outer_raw) + len(inner_raw))
    assert_passes(data, size)
    assert_bytes_exceeded(data, size - 1, monkeypatch)


def test_form_deeper_than_40_levels_contributes_no_bytes(monkeypatch):
    # Fails if forms deeper than depth 40 (not parsed by PDFium) have their bytes counted.
    # 42 forms: depths 1..40 are parsed; depth 41 and depth 42 are not.
    objects = {}
    form_size = 120
    for k in range(1, 43):
        num = 100 + k  # objects 101..142
        if k < 42:
            body = padded(b"/FNext Do ", form_size)
            nxt = 100 + (k + 1)
            objects[num] = stream(
                body,
                b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
                b" /Resources << /XObject << /FNext " + str(nxt).encode() + b" 0 R >> >>",
            )
        else:
            objects[num] = stream(
                padded(b"0 0 1 1 re f ", form_size),
                b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]",
            )
    page_raw = b"/F1 Do"
    data = page_pdf(
        [page_raw],
        resources=b"<< /XObject << /F1 101 0 R >> >>",
        objects=objects,
    )
    size = len(page_raw) + 40 * form_size
    assert_passes(data, size)
    assert_bytes_exceeded(data, size - 1, monkeypatch)
