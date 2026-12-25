"""Appearance streams of /AP under a byte bound (issue #192).

Files come from the byte-level builder (and the synthetic byte-level
encryptor for encrypted files); expected values come from the construction
(AGENTS.md, rule 2). No script or appearance content is executed by the tests.
"""

from __future__ import annotations

import dataclasses
import io
import json
import re
import subprocess
import sys
import time
import tracemalloc
import zlib
from pathlib import Path

import pikepdf
import pytest

import pdfacts
from pdfacts import Matrix, ObjectRef, Rect, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.qpdf import _AP_WARNED, _BEYOND_BOUND, _STREAM_ELSEWHERE
from pdfacts.core.strings import Name, NameEncoding, decode_name
from synthetic.builder import build, build_with_object_stream, stream
from synthetic.encryption import encrypt

INVALID = UnknownReason.INVALID
UNREADABLE = UnknownReason.UNREADABLE
NOT_READ = UnknownReason.NOT_READ

DRAWN = b"0 1 m 9 1 l S"
AP_20_BODY = stream(DRAWN, b"/BBox [0 0 10 10] /Matrix [1 0 0 1 2 3]")
BBOX_20 = Rect(0, 0, 10, 10)
MATRIX_20 = Matrix(1, 0, 0, 1, 2, 3)


def flate_stream(data: bytes, entries: bytes = b"/BBox [0 0 10 10]") -> bytes:
    comp = zlib.compress(data)
    extra = b" " + entries if entries else b""
    return b"<< /Length %d /Filter /FlateDecode%s >>\nstream\n%s\nendstream" % (
        len(comp),
        extra,
        comp,
    )


def page_file(
    annots: bytes,
    objects: dict[int, bytes],
    catalog_extra: bytes = b"",
    page_extra: bytes = b"",
) -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R" + catalog_extra + b" >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << /Font << /F1 8 0 R >> >> /Contents 9 0 R"
                + page_extra
                + (b" /Annots [" + annots + b"]" if annots else b"")
                + b" >>"
            ),
            8: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            9: stream(b"BT /F1 12 Tf 20 40 Td (page text) Tj ET 0 1 0 rg 10 60 30 20 re f"),
            **objects,
        },
        1,
    )


def one_widget_file(
    ap_entry: bytes, objects: dict[int, bytes] | None = None, ft: bytes = b"/FT /Tx"
) -> bytes:
    widget = (
        b"<< /Type /Annot /Subtype /Widget "
        + ft
        + b" /T (w) /Rect [10 10 50 30] /F 4 "
        + ap_entry
        + b" >>"
    )
    return page_file(
        b"5 0 R",
        {5: widget, 20: AP_20_BODY, 21: stream(b"", b"/BBox [0 0 20 20]"), **(objects or {})},
    )


def appearances_of(data: bytes, max_bytes: int = 1000, password: str | None = None):
    with pdfacts.open(data, password=password) as document:
        return pdfacts.appearances(document, 0, max_bytes)


# --- presence, kinds, order, states ------------------------------------------


def test_no_ap_gives_no_items():
    assert appearances_of(one_widget_file(b"")) == ()


def test_appearance_written_as_one_stream():
    found = appearances_of(one_widget_file(b"/AP << /N 20 0 R >>"))
    assert not isinstance(found, Unknown) and len(found) == 1
    s = found[0]
    assert isinstance(s, pdfacts.AppearanceStream)
    assert s.annotation == pdfacts.AnnotationRef(
        page_index=0, annotation_index=0, kind="Widget", object_number=5, generation=0
    )
    assert s.kind is pdfacts.AppearanceKind.NORMAL
    assert s.kind.value == "N"
    assert s.state is None
    assert s.ref == ObjectRef(object_number=20, generation=0)
    assert s.bbox == BBOX_20
    assert s.matrix == MATRIX_20
    assert s.data == DRAWN


def test_n_r_d_order_and_state_names_in_byte_order():
    ap = (
        b"/AP << /D 30 0 R /R << /On 31 0 R /Off 32 0 R >>"
        b" /N << /b 33 0 R /Off 20 0 R /a 34 0 R >> >>"
    )
    objects = {
        30: stream(b"D stream", b"/BBox [0 0 30 30]"),
        31: stream(b"R On", b"/BBox [0 0 31 31]"),
        32: stream(b"R Off", b"/BBox [0 0 32 32]"),
        33: stream(b"N b", b"/BBox [0 0 33 33]"),
        34: stream(b"N a", b"/BBox [0 0 34 34]"),
    }
    found = appearances_of(one_widget_file(ap, objects))
    assert not isinstance(found, Unknown) and len(found) == 6
    kinds = [s.kind for s in found]
    assert kinds == [
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.ROLLOVER,
        pdfacts.AppearanceKind.ROLLOVER,
        pdfacts.AppearanceKind.DOWN,
    ]
    states = [s.state for s in found]
    expected_names = [
        Name(b"Off", "Off", NameEncoding.UTF8),
        Name(b"a", "a", NameEncoding.UTF8),
        Name(b"b", "b", NameEncoding.UTF8),
        Name(b"Off", "Off", NameEncoding.UTF8),
        Name(b"On", "On", NameEncoding.UTF8),
    ]
    assert states[:5] == expected_names
    for row_state, raw_b in zip(states[:5], (b"Off", b"a", b"b", b"Off", b"On"), strict=True):
        assert row_state is not None
        assert row_state.raw == raw_b and row_state.text == raw_b.decode("utf-8")
        assert row_state.encoding is NameEncoding.UTF8
    assert states[5] is None
    assert [s.ref.object_number for s in found if isinstance(s.ref, ObjectRef)] == [
        20,
        34,
        33,
        32,
        31,
        30,
    ]
    assert [s.data for s in found] == [
        DRAWN,
        b"N a",
        b"N b",
        b"R Off",
        b"R On",
        b"D stream",
    ]


def test_checkbox_with_drawn_off_and_empty_on():
    drawn_off = stream(b"0 0 m 8 8 l S", b"/BBox [0 0 10 10]")
    empty_on = stream(b"", b"/BBox [0 0 10 10]")
    # A pushbutton-free checkbox field: /FT /Btn, Print flag /F 4 (bit 3), no Radio flag in /Ff.
    off_raw, on_raw = b"Off", b"On"
    ap = b"/AP << /N << /" + off_raw + b" 20 0 R /" + on_raw + b" 21 0 R >> >>"
    data = one_widget_file(ap, {20: drawn_off, 21: empty_on}, ft=b"/FT /Btn")
    assert b"/FT /Btn" in data and b"/FT /Tx" not in data and b"/F 4" in data
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 2
    off_row, on_row = found
    assert off_row.state == Name(off_raw, "Off", NameEncoding.UTF8)
    assert off_row.state.raw == off_raw and off_row.state.text == "Off"
    assert off_row.state.encoding is NameEncoding.UTF8
    assert off_row.data == b"0 0 m 8 8 l S"
    assert on_row.state == Name(on_raw, "On", NameEncoding.UTF8)
    assert on_row.state.raw == on_raw and on_row.state.text == "On"
    assert on_row.state.encoding is NameEncoding.UTF8
    assert on_row.data == b""
    assert isinstance(on_row.data, bytes) and on_row.data != off_row.data


def test_annotations_in_annots_order_including_non_widgets():
    data = page_file(
        b"5 0 R 6 0 R 7 0 R",
        {
            5: (
                b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w) /Rect [0 0 10 10]"
                b" /AP << /N 20 0 R >> >>"
            ),
            6: (
                b"<< /Type /Annot /Subtype /Link /Rect [20 0 40 20]"
                b" /AP << /D 21 0 R /N 20 0 R >> >>"
            ),
            7: b"<< /Type /Annot /Subtype /Highlight /Rect [0 0 5 5] >>",
            20: stream(b"s20"),
            21: stream(b"s21"),
        },
    )
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 3
    assert [s.annotation.annotation_index for s in found] == [0, 1, 1]
    assert [s.annotation.kind for s in found] == ["Widget", "Link", "Link"]
    assert [s.kind for s in found] == [
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.DOWN,
    ]


# --- invalid /AP entries and null handling ------------------------------------


@pytest.mark.parametrize(
    "ap_entry, expected_count, expected_desc",
    [
        (b"/AP 5", 1, (None, None, INVALID)),
        (b"/AP (bad)", 1, (None, None, INVALID)),
        (b"/AP [20 0 R]", 1, (None, None, INVALID)),
        (b"/AP null", 0, None),
        (b"/AP 99 0 R", 0, None),
        (b"/AP << /N null /R 21 0 R >>", 1, ("R", None, None)),
        (b"/AP << /N 99 0 R /R 21 0 R >>", 1, ("R", None, None)),
        (b"/AP << /N 5 /R 21 0 R >>", 2, "two-first-bad-N"),
        (b"/AP << /N [] >>", 1, ("N", None, INVALID)),
        (b"/AP << /N << >> >>", 0, None),
    ],
    ids=[
        "AP int",
        "AP string",
        "AP array",
        "AP null",
        "AP dangling ref",
        "N null R present",
        "N dangling R present",
        "N int R present",
        "N array",
        "N empty states dict",
    ],
)
def test_ap_entry_shapes(ap_entry, expected_count, expected_desc):
    found = appearances_of(one_widget_file(ap_entry))
    assert not isinstance(found, Unknown) and len(found) == expected_count
    if expected_count == 1 and isinstance(expected_desc, tuple):
        kind_letter, state, reason = expected_desc
        row = found[0]
        if kind_letter is None:
            assert row.kind is None
        else:
            assert row.kind is not None and row.kind.value == kind_letter
        assert row.state == state
        if reason is INVALID:
            assert isinstance(row.data, Unknown) and row.data.reason is INVALID
            assert row.ref is None and row.bbox is None and row.matrix is None
        else:
            assert row.data == b""
    elif expected_count == 2:
        assert found[0].kind.value == "N" and isinstance(found[0].data, Unknown)
        assert found[0].data.reason is INVALID
        assert found[1].kind.value == "R" and found[1].data == b""


def test_state_entries_that_are_not_streams_and_null_states():
    ap = (
        b"/AP << /N << /Yes 5 /Off 20 0 R /Null null /Dict << /X 1 >>"
        b" /Dangling 99 0 R /Bool false >> >>"
    )
    found = appearances_of(one_widget_file(ap))
    assert not isinstance(found, Unknown) and len(found) == 4
    assert [s.state.text for s in found if s.state is not None] == ["Bool", "Dict", "Off", "Yes"]
    for row in found:
        if row.state.text == "Off":
            assert row.data == DRAWN and row.ref == ObjectRef(object_number=20, generation=0)
        else:
            assert isinstance(row.data, Unknown) and row.data.reason is INVALID
            assert row.ref is None


# --- max_bytes and stream decoding --------------------------------------------


@pytest.mark.parametrize("kind_source", ["flate", "plain"])
def test_exactly_max_bytes_and_one_more(kind_source):
    payload = b"0123456789"
    body = flate_stream(payload) if kind_source == "flate" else stream(payload)
    data = one_widget_file(b"/AP << /N 20 0 R >>", {20: body})
    assert appearances_of(data, 10)[0].data == payload
    over = appearances_of(data, 9)[0]
    assert over.data == Unknown(NOT_READ, _BEYOND_BOUND)
    assert over.bbox == (BBOX_20 if kind_source == "flate" else None)


def test_max_bytes_bounds_all_data_of_the_call_together():
    objects = {
        20: stream(b"12345"),
        21: stream(b"abcdef"),
        22: stream(b"xyz"),
        23: stream(b"67"),
    }
    widgets = {
        10 + i: (
            b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w%d) /Rect [%d 0 %d 20]"
            b" /AP << /N %d 0 R >> >>" % (i, 20 * i, 20 * i + 10, 20 + i)
        )
        for i in range(4)
    }
    data = page_file(b"10 0 R 11 0 R 12 0 R 13 0 R", {**objects, **widgets})
    got10 = appearances_of(data, 10)
    assert [s.data for s in got10] == [
        b"12345",
        Unknown(NOT_READ, _BEYOND_BOUND),
        b"xyz",
        b"67",
    ]
    got16 = appearances_of(data, 16)
    assert [s.data for s in got16] == [b"12345", b"abcdef", b"xyz", b"67"]


def test_a_shared_stream_is_counted_once_against_the_bound():
    data = page_file(
        b"5 0 R 6 0 R 7 0 R",
        {
            5: (b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP << /N 20 0 R >> >>"),
            6: b"<< /Type /Annot /Subtype /Widget /Rect [20 0 30 10] /AP << /N 20 0 R >> >>",
            7: b"<< /Type /Annot /Subtype /Widget /Rect [40 0 50 10] /AP << /N 21 0 R >> >>",
            20: stream(b"12345"),
            21: stream(b"abcd"),
        },
    )
    at9 = appearances_of(data, 9)
    assert [s.data for s in at9] == [b"12345", b"12345", b"abcd"]
    assert at9[0].data is at9[1].data
    at8 = appearances_of(data, 8)
    assert [s.data for s in at8] == [b"12345", b"12345", Unknown(NOT_READ, _BEYOND_BOUND)]


def test_thousands_of_annotations_share_one_ap_and_one_stream(monkeypatch):
    from pdfacts.backends import qpdf as qpdf_backend

    calls = []
    real = qpdf_backend._stream_under_bound

    def spy(stream, bound, filters):
        calls.append(stream.objgen)
        return real(stream, bound, filters)

    monkeypatch.setattr(qpdf_backend, "_stream_under_bound", spy)
    n = 3000
    payload = b"shared appearance stream bytes"
    objects = {
        20: b"<< /N << /Yes 21 0 R >> >>",
        21: stream(payload, b"/BBox [0 0 20 20]"),
    }
    nums = []
    for i in range(n):
        num = 100 + i
        nums.append(num)
        objects[num] = b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP 20 0 R >>"
    data = page_file(b" ".join(b"%d 0 R" % num for num in nums), objects)
    t0 = time.monotonic()
    found = appearances_of(data, len(payload))
    elapsed = time.monotonic() - t0
    assert not isinstance(found, Unknown) and len(found) == n
    assert [s.annotation.annotation_index for s in found[:3]] == [0, 1, 2]
    assert found[0].annotation.object_number == 100
    assert found[-1].annotation.object_number == 100 + n - 1
    assert all(s.data == payload for s in found)
    assert found[0].data is found[-1].data
    expected_yes = Name(b"Yes", "Yes", NameEncoding.UTF8)
    assert all(s.state == expected_yes for s in found)
    assert found[0].state.raw == b"Yes" and found[0].state.text == "Yes"
    assert found[0].state.encoding is NameEncoding.UTF8
    assert found[0].state is found[-1].state
    assert calls == [calls[0]] and len(calls) == 1
    assert elapsed < 2.0, elapsed


def test_other_filter_and_damaged_flate_and_trailing_bytes():
    other_filter = one_widget_file(
        b"/AP << /N 20 0 R >>",
        {20: stream(b"68656c6c6f", b"/Filter /ASCIIHexDecode /BBox [0 0 10 10]")},
    )
    s = appearances_of(other_filter)[0]
    assert isinstance(s.data, Unknown) and s.data.reason is NOT_READ

    damaged = one_widget_file(
        b"/AP << /N 20 0 R >>",
        {20: stream(b"\xff\xff\xff\xff\xff\xff", b"/Filter /FlateDecode /BBox [0 0 10 10]")},
    )
    d = appearances_of(damaged)[0]
    assert isinstance(d.data, Unknown) and d.data.reason is UNREADABLE
    # BBox of a damaged stream is still known and exact.
    assert d.bbox == BBOX_20

    comp = zlib.compress(b"clean body")
    raw_trailing = (
        b"<< /Length %d /Filter /FlateDecode /BBox [0 0 10 10] >>\nstream\n%s\nendstream"
        % (
            len(comp) + 5,
            comp + b"JUNK!",
        )
    )
    s_trail = appearances_of(one_widget_file(b"/AP << /N 20 0 R >>", {20: raw_trailing}))[0]
    assert s_trail.data == b"clean body"


@pytest.mark.parametrize(
    "wrong", [True, False, 1.5, "100", None], ids=["bool1", "bool0", "float", "str", "None"]
)
def test_max_bytes_validation(wrong):
    data = one_widget_file(b"/AP << /N 20 0 R >>")
    with pdfacts.open(data) as document:
        with pytest.raises(TypeError, match="max_bytes"):
            pdfacts.appearances(document, 0, wrong)
        with pytest.raises(ValueError, match="max_bytes"):
            pdfacts.appearances(document, 0, -1)
        with pytest.raises(TypeError):
            pdfacts.appearances(document, 0)
        with pytest.raises(TypeError):
            pdfacts.appearances(b"not doc", 0, 10)
        document.close()
        with pytest.raises(pdfacts.ClosedError):
            pdfacts.appearances(document, 0, 10)


# --- max_items_per_page and shared streams ------------------------------------


def test_max_items_per_page_bounds_streams_before_data_read():
    states = " ".join(f"/S{i} {20 + i} 0 R" for i in range(6)).encode()
    streams = {20 + i: stream(bytes([65 + i]) * 3) for i in range(6)}
    ap = b"/AP << /N << " + states + b" >> >>"
    data = one_widget_file(ap, streams)
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=5)) as document:
        with pytest.raises(pdfacts.LimitExceededError) as raised:
            pdfacts.appearances(document, 0, 100)
    assert raised.value.limit == "max_items_per_page"
    assert raised.value.allowed == 5
    assert raised.value.found == 6
    # The exact limit allows all six, and one annotation count (1) never tripped the limit.
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=6)) as document:
        assert len(pdfacts.appearances(document, 0, 100)) == 6
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=5)) as document:
        try:
            pdfacts.appearances(document, 0, 100)
        except pdfacts.LimitExceededError:
            pass
        assert pdfacts.annotations(document, 0) == ()
        assert len(pdfacts.widgets(document, 0)) == 1


def test_max_items_per_page_reads_no_data_when_exceeded(monkeypatch):
    from pdfacts.backends import qpdf as qpdf_backend

    calls = []
    real = qpdf_backend._stream_under_bound

    def spy(stream, bound, filters):
        calls.append(stream.objgen)
        return real(stream, bound, filters)

    monkeypatch.setattr(qpdf_backend, "_stream_under_bound", spy)
    states = " ".join(f"/S{i} {20 + i} 0 R" for i in range(4)).encode()
    streams = {20 + i: stream(b"abc") for i in range(4)}
    data = one_widget_file(b"/AP << /N << " + states + b" >> >>", streams)
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=3)) as document:
        with pytest.raises(pdfacts.LimitExceededError):
            pdfacts.appearances(document, 0, 100)
    assert calls == []


def test_external_file_stream_and_same_stream_under_n_and_r(monkeypatch):
    from pdfacts.backends import qpdf as qpdf_backend

    calls = []
    real = qpdf_backend._stream_under_bound

    def spy(stream, bound, filters):
        calls.append(stream.objgen)
        return real(stream, bound, filters)

    monkeypatch.setattr(qpdf_backend, "_stream_under_bound", spy)
    external = one_widget_file(b"/AP << /N 20 0 R >>", {20: stream(b"abc", b"/F (other.bin)")})
    assert appearances_of(external, 1000)[0].data == Unknown(NOT_READ, _STREAM_ELSEWHERE)
    calls.clear()
    both = appearances_of(one_widget_file(b"/AP << /N 20 0 R /R 20 0 R >>"))
    assert not isinstance(both, Unknown) and len(both) == 2
    assert both[0].kind is pdfacts.AppearanceKind.NORMAL
    assert both[1].kind is pdfacts.AppearanceKind.ROLLOVER
    assert both[0].data is both[1].data == DRAWN
    assert len(calls) == 1


def test_two_widgets_sharing_a_stream_each_list_it_and_data_read_once(monkeypatch):
    from pdfacts.backends import qpdf as qpdf_backend

    calls = []
    real = qpdf_backend._stream_under_bound

    def spy(stream, bound, filters):
        calls.append(stream.objgen)
        return real(stream, bound, filters)

    monkeypatch.setattr(qpdf_backend, "_stream_under_bound", spy)
    data = page_file(
        b"5 0 R 6 0 R",
        {
            5: (
                b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (a) /Rect [0 0 10 10]"
                b" /AP << /N 20 0 R >> >>"
            ),
            6: (
                b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (b) /Rect [20 0 30 10]"
                b" /AP << /N 20 0 R >> >>"
            ),
            20: AP_20_BODY,
        },
    )
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 2
    assert found[0].annotation.object_number == 5 and found[1].annotation.object_number == 6
    assert found[0].ref == found[1].ref == ObjectRef(object_number=20, generation=0)
    assert found[0].data == found[1].data == DRAWN
    assert found[0].data is found[1].data
    assert len(calls) == 1


# --- unknown of the page as a whole, and warnings ------------------------------


def test_where_list_of_annotations_is_unknown_same_unknown():
    # /Annots not an array: the list is unknown in both readers.
    d1 = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << >> /Annots 5 >>"
            ),
        },
        1,
    )
    with pdfacts.open(d1) as document:
        ann = pdfacts.annotations(document, 0)
        ap = pdfacts.appearances(document, 0, 100)
    assert isinstance(ann, Unknown) and ap == ann

    # QPDF cannot give the file's values: /Annots list unknown -> same Unknown.
    clean = one_widget_file(b"/AP << /N 20 0 R >>")
    junk = b"x" * 1024 + clean
    with pdfacts.open(junk) as document:
        ann = pdfacts.annotations(document, 0)
        ap = pdfacts.appearances(document, 0, 100)
    assert isinstance(ann, Unknown) and ap == ann


def test_ten_broken_streams_spent_views_whole_unknown_and_no_other_fact_lost():
    objects = {
        5: (
            b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (clean)"
            b" /Rect [0 0 10 10] /AP << /N 20 0 R >> >>"
        ),
        20: stream(b"clean normal bytes", b"/BBox [0 0 10 10]"),
    }
    broken_nums = []
    for i in range(10):
        wnum = 50 + i
        s_num = 80 + i
        b_num = 60 + i
        objects[wnum] = (
            b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (b%d) /Rect [%d 0 %d 20]"
            b" /AP << /R %d 0 R >> >>" % (i, 30 + 12 * i, 38 + 12 * i, s_num)
        )
        objects[s_num] = stream(b"0 0 m 10 %d l S" % (i + 1), b"/BBox %d 0 R" % b_num)
        objects[b_num] = b"18446744073709551617"
        broken_nums.append(b"%d 0 R" % wnum)
    listed = b"5 0 R " + b" ".join(broken_nums)
    data = page_file(listed, objects)

    for order in ("text-first", "appearances-first"):
        limits = pdfacts.Limits(max_forms_per_page=50)
        with pdfacts.open(data, limits=limits) as doc:
            warn_open = list(doc.warnings)
            if order == "text-first":
                g2_before = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V2)
                g3_before = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V3)
                paths_before = pdfacts.paths(doc, 0)
                assert list(doc.warnings) == warn_open
            ap = pdfacts.appearances(doc, 0, 1000)
            assert list(doc.warnings) == warn_open
            # Item 2: nothing inferred from _SPENT; when the call's views run out,
            # the whole call is Unknown.
            assert isinstance(ap, Unknown) and ap.reason is UNREADABLE
            assert ap.detail == qpdf_backend._AP_SPENT and "views" in ap.detail
            g2_after = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V2)
            g3_after = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V3)
            paths_after = pdfacts.paths(doc, 0)
            assert list(doc.warnings) == warn_open
            if order == "text-first":
                assert (
                    g2_after == g2_before and g3_after == g3_before and paths_after == paths_before
                )
            else:
                with pdfacts.open(data, limits=limits) as fresh:
                    assert g2_after == pdfacts.glyphs(fresh, 0, rules=pdfacts.TextRules.V2)
                    assert g3_after == pdfacts.glyphs(fresh, 0, rules=pdfacts.TextRules.V3)
                    assert paths_after == pdfacts.paths(fresh, 0)
            with pdfacts.open(data, limits=limits) as fresh:
                assert pdfacts.widgets(doc, 0) == pdfacts.widgets(fresh, 0)
                assert pdfacts.annotations(doc, 0) == pdfacts.annotations(fresh, 0)
            assert list(doc.warnings) == warn_open


# --- encrypted file -------------------------------------------------------------


def test_encrypted_appearance_streams_decoded_once_and_bounded():
    plain_n = b"0 0 m 12 12 l S"
    plain_d = b"0 0 5 5 re f"
    data = page_file(
        b"5 0 R 6 0 R",
        {
            5: (
                b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (a) /Rect [0 0 40 40]"
                b" /AP << /N 20 0 R /D 21 0 R >> >>"
            ),
            6: (
                b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (b) /Rect [50 0 90 40]"
                b" /AP << /N 20 0 R >> >>"
            ),
            20: flate_stream(plain_n, b"/BBox [0 0 40 40]"),
            21: stream(plain_d, b"/BBox [0 0 20 20] /Matrix [2 0 0 2 0 0]"),
        },
        catalog_extra=b" /AcroForm << /Fields [5 0 R 6 0 R] >>",
    )
    enc = encrypt(
        data,
        user="u",
        owner="o",
        R=4,
        aes=False,
        metadata=False,
        compress=False,
        object_streams=False,
    )
    assert plain_n not in enc and plain_d not in enc
    # Expected object references from the constructed encrypted bytes alone (rule 2).
    streams_found = [
        (int(m.group(1)), int(m.group(2)), m.group(3))
        for m in re.finditer(rb"(\d+) (\d+) obj\n(<<[^\n]*>>)\nstream", enc)
    ]
    n_obj = next((n, g) for n, g, d in streams_found if b"/Filter /FlateDecode" in d)
    d_obj = next((n, g) for n, g, d in streams_found if b"/Matrix" in d)

    found = appearances_of(enc, 1000, password="u")
    assert not isinstance(found, Unknown) and len(found) == 3
    assert [s.kind.value for s in found] == ["N", "D", "N"]
    assert [s.data for s in found] == [plain_n, plain_d, plain_n]
    assert found[0].data is found[2].data
    assert found[0].ref == ObjectRef(object_number=n_obj[0], generation=n_obj[1])
    assert found[1].ref == ObjectRef(object_number=d_obj[0], generation=d_obj[1])
    assert found[1].bbox == Rect(0, 0, 20, 20)
    assert found[1].matrix == Matrix(2, 0, 0, 2, 0, 0)
    over = appearances_of(enc, len(plain_n) - 1, password="u")
    assert isinstance(over[0].data, Unknown) and over[0].data.reason is NOT_READ


# --- model validation ------------------------------------------------------------


def test_appearance_stream_model_is_frozen_kw_only_and_checks_types():
    kind = pdfacts.AppearanceKind.NORMAL
    assert kind.value == "N"
    assert pdfacts.AppearanceKind.ROLLOVER.value == "R"
    assert pdfacts.AppearanceKind.DOWN.value == "D"
    ref_obj = pdfacts.AnnotationRef(
        page_index=0, annotation_index=0, kind="Widget", object_number=5, generation=0
    )
    with pytest.raises(TypeError):
        pdfacts.AppearanceStream(
            ref_obj, kind, None, ObjectRef(object_number=20, generation=0), None, None, b""
        )
    unreadable = pdfacts.Unknown(pdfacts.UnknownReason.UNREADABLE, "constructed")
    with pytest.raises(ValueError, match="ref"):
        pdfacts.AppearanceStream(
            annotation=ref_obj, kind=kind, state=None, ref=None, bbox=None, matrix=None, data=b""
        )
    none_kind = pdfacts.AppearanceStream(
        annotation=ref_obj, kind=None, state=None, ref=None, bbox=None, matrix=None, data=unreadable
    )
    assert none_kind.kind is None and none_kind.ref is None
    ok = pdfacts.AppearanceStream(
        annotation=ref_obj,
        kind=kind,
        state=None,
        ref=ObjectRef(object_number=20, generation=0),
        bbox=None,
        matrix=None,
        data=b"x",
    )
    assert ok.data == b"x"
    with pytest.raises(dataclasses.FrozenInstanceError):
        ok.data = b"y"  # type: ignore[misc]
    right = {
        "annotation": ref_obj,
        "kind": kind,
        "state": None,
        "ref": ObjectRef(object_number=20, generation=0),
        "bbox": None,
        "matrix": None,
        "data": b"",
    }
    pdfacts.AppearanceStream(**right)
    for name, wrong in (
        ("annotation", 1),
        ("kind", "X"),
        ("state", "Off"),
        ("bbox", (0, 0, 1, 1)),
        ("matrix", [1, 0, 0, 1, 0, 0]),
        ("data", None),
        ("ref", 3),
    ):
        with pytest.raises(TypeError, match=f"^{name} must be"):
            pdfacts.AppearanceStream(**{**right, name: wrong})


# --- memory test under a small bound (scratch under bench/out) -------------------


MEMORY_CHILD = r"""
import json
import os
import resource
import sys
import threading
import time
from pathlib import Path

CAP = int(sys.argv[2])
BOUND = int(sys.argv[3])
done = threading.Event()
FACTOR = 1 if sys.platform == "darwin" else 1024


def watch():
    while not done.is_set():
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
        if rss > CAP:
            os._exit(70)
        done.wait(0.01)


threading.Thread(target=watch, daemon=True).start()

import pdfacts

with pdfacts.open(Path(sys.argv[1]).read_bytes()) as document:
    base_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
    started = time.process_time()
    found = pdfacts.appearances(document, 0, BOUND)
    read_cpu = time.process_time() - started
done.set()
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
base_rss = min(base_rss, peak)
ok = isinstance(found, tuple)
reasons = (
    {s.data.reason.value for s in found}
    if ok and all(isinstance(s.data, pdfacts.Unknown) for s in found)
    else None
)
print(json.dumps({
    "count": len(found) if ok else -1,
    "reasons": sorted(reasons) if reasons is not None else None,
    "peak_mb": peak / (1024 * 1024),
    "grown_mb": (peak - base_rss) / (1024 * 1024),
    "read_cpu": read_cpu,
}))
"""


def _read_inflating_appearances(megabytes: int) -> dict:
    """Read, in a child, eight appearance streams of `megabytes` MiB each, inflated."""
    comp = zlib.compress(bytes(megabytes << 20), 1)
    body = b"<< /Length %d /Filter /FlateDecode /BBox [0 0 10 10] >>\nstream\n%s\nendstream" % (
        len(comp),
        comp,
    )
    states = " ".join(f"/S{i} {20 + i} 0 R" for i in range(8)).encode()
    objects = {20 + i: body for i in range(8)}
    data = one_widget_file(b"/AP << /N << " + states + b" >> >>", objects)
    scratch = Path(__file__).resolve().parent.parent / "bench" / "out"
    scratch.mkdir(parents=True, exist_ok=True)
    pdf_path = scratch / f"appearance-bomb-192-{megabytes}.pdf"
    pdf_path.write_bytes(data)
    proc = subprocess.run(
        [sys.executable, "-c", MEMORY_CHILD, str(pdf_path), str(1_200_000_000), "1000"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, (proc.returncode, proc.stderr[-2000:])
    summary = json.loads(proc.stdout.strip().splitlines()[-1])
    assert summary["count"] == 8 and summary["reasons"] == ["not-read"], summary
    return summary


def test_large_inflating_appearance_streams_under_shared_bound_use_bounded_memory():
    large = _read_inflating_appearances(32)
    # What the read added to the process: 256 MiB of data is never inflated.
    # The process's own size before the read depends on the platform (about
    # 100 MiB on macOS, 140 MiB on Linux), so it is no bound.
    assert large["grown_mb"] < 32.0, large
    # Nor is it inflated and dropped: 32 times the data takes many times as
    # long to inflate, a read that stops at the bound about as long. A bound
    # in seconds would measure the machine (#304).
    small = _read_inflating_appearances(1)
    assert large["read_cpu"] < 3 * max(small["read_cpu"], 5e-3), (small, large)


def test_non_utf8_state_name_listed_and_read():
    ap = b"/AP << /N << /#FF#FE 20 0 R /Off 21 0 R >> >>"
    data = one_widget_file(ap, {20: stream(b"non-utf8 state"), 21: stream(b"off stream")})
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 2
    assert [s.state.raw for s in found if s.state is not None] == [b"Off", b"\xff\xfe"]
    states = [s.state for s in found]
    assert states[0] == Name(b"Off", "Off", NameEncoding.UTF8)
    assert states[1] == Name(b"\xff\xfe", "\xff\xfe", NameEncoding.LATIN1)
    assert [s.data for s in found] == [b"off stream", b"non-utf8 state"]


def test_state_name_multibyte_utf8_raw_text_and_encoding():
    raw_utf8 = bytes([0xC3, 0xA9])  # U+00E9 LATIN SMALL LETTER E WITH ACUTE in UTF-8
    escaped_key = b"/" + b"".join(b"#" + f"{b:02X}".encode("ascii") for b in raw_utf8)
    ap = b"/AP << /N << " + escaped_key + b" 20 0 R >> >>"
    found = appearances_of(one_widget_file(ap, {20: stream(b"utf8 state body")}))
    assert not isinstance(found, Unknown) and len(found) == 1
    st = found[0].state
    assert st is not None
    assert st.raw == raw_utf8 and st.text == "\xe9" and st.encoding is NameEncoding.UTF8
    assert st == Name(raw_utf8, "\xe9", NameEncoding.UTF8)
    assert found[0].data == b"utf8 state body"


def test_shared_broken_bbox_both_unreadable_in_both_orders():
    objects = {
        5: (
            b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (a)"
            b" /Rect [0 0 10 10] /AP << /N 22 0 R >> >>"
        ),
        6: (
            b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (b)"
            b" /Rect [20 0 30 10] /AP << /N 23 0 R >> >>"
        ),
        22: stream(b"stream A bytes", b"/BBox 31 0 R"),
        23: stream(b"stream B bytes", b"/BBox 31 0 R"),
        31: b"<< /A 1 /A 2 >>",
    }
    for order in (b"5 0 R 6 0 R", b"6 0 R 5 0 R"):
        found = appearances_of(page_file(order, objects))
        assert not isinstance(found, Unknown) and len(found) == 2
        assert all(isinstance(s.data, Unknown) and s.data.reason is UNREADABLE for s in found)
        assert all(s.ref is None and s.bbox is None and s.matrix is None for s in found)


def test_clean_call_uses_one_quiet_view(monkeypatch):
    opens = []
    real_open = qpdf_backend._QuietView._open

    def count_open(self):
        opens.append(1)
        return real_open(self)

    monkeypatch.setattr(qpdf_backend._QuietView, "_open", count_open)
    data = page_file(
        b"5 0 R 6 0 R",
        {
            5: (b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP << /N 20 0 R >> >>"),
            6: (
                b"<< /Type /Annot /Subtype /Widget /Rect [20 0 30 10]"
                b" /AP << /N 20 0 R /D 21 0 R >> >>"
            ),
            20: stream(b"clean twenty"),
            21: stream(b"clean twenty one"),
        },
    )
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 3
    assert opens == [1]


def test_duplicate_n_key_in_ap_unreadable_not_stream_shared_and_not(monkeypatch):
    objects = {
        5: stream(b"stream five"),
        6: stream(b"stream six"),
        21: b"<< /N 5 0 R /N 6 0 R >>",
        22: b"<< /N 6 0 R >>",
        23: stream(b"clean stream 23"),
    }
    data1 = page_file(
        b"10 0 R 11 0 R",
        {
            **objects,
            10: b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP 21 0 R >>",
            11: b"<< /Type /Annot /Subtype /Widget /Rect [20 0 30 10] /AP 22 0 R >>",
        },
    )
    found1 = appearances_of(data1)
    assert not isinstance(found1, Unknown) and len(found1) == 2
    # Planning warning on /AP makes every planned item of the page the failed row.
    assert all(f.kind is None and f.data == Unknown(UNREADABLE, _AP_WARNED) for f in found1)

    # Shared broken indirect /AP 20: every annotation naming it gets the same unreadable /AP.
    objects[20] = b"<< /N 5 0 R /N 6 0 R >>"
    data2 = page_file(
        b"10 0 R 11 0 R",
        {
            **objects,
            10: b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP 20 0 R >>",
            11: b"<< /Type /Annot /Subtype /Widget /Rect [20 0 30 10] /AP 20 0 R >>",
        },
    )
    found2 = appearances_of(data2)
    assert not isinstance(found2, Unknown) and len(found2) == 2
    assert all(f.kind is None and f.data == Unknown(UNREADABLE, _AP_WARNED) for f in found2)

    # Direct /AP with duplicate /N: main-view annotations() is Unknown, while
    # appearances() reads in its own quiet view and gives one unreadable item
    # without adding a warning to Document.warnings.
    data3 = page_file(
        b"10 0 R",
        {
            **objects,
            10: (
                b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP << /N 5 0 R /N 6 0 R >> >>"
            ),
        },
    )
    with pdfacts.open(data3) as document:
        warn0 = list(document.warnings)
        ap = pdfacts.appearances(document, 0, 100)
        assert list(document.warnings) == warn0
        ann = pdfacts.annotations(document, 0)
    assert isinstance(ann, Unknown)
    assert not isinstance(ap, Unknown) and len(ap) == 1
    assert ap[0].kind is None and ap[0].data == Unknown(UNREADABLE, _AP_WARNED)


def test_states_dict_warning_kind_unreadable_shared_and_not(monkeypatch):
    objects = {
        40: b"<< /Yes 21 0 R /Yes 22 0 R >>",
        21: stream(b"yes21"),
        22: stream(b"yes22"),
        23: stream(b"r clean"),
    }
    # Not shared: one widget with a states dict that warns on lookup and clean R.
    found1 = appearances_of(one_widget_file(b"/AP << /N 40 0 R /R 23 0 R >>", objects))
    # /N states dict warning during planning -> both planned items failed rows.
    _assert_all_failed_rows(found1, 2)

    # Shared states dict with a child stream that warns: planned once, good sibling kept.
    child_bad = b"<< /Length 4 /BBox [0 0 5 5] /BBox [0 0 8 8] >>\nstream\nabcd\nendstream"
    shared_states = b"<< /A 50 0 R /B 51 0 R >>"
    calls = []
    real_names = qpdf_backend._names_in

    def spy(*args, **kwargs):
        calls.append(1)
        return real_names(*args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_names_in", spy)
    objects2 = {
        **objects,
        40: shared_states,
        50: child_bad,
        51: stream(b"b clean"),
        10: (
            b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP << /N 40 0 R /R 23 0 R >> >>"
        ),
        11: (
            b"<< /Type /Annot /Subtype /Widget /Rect [20 0 30 10] /AP << /N 40 0 R /R 23 0 R >> >>"
        ),
    }
    data2 = page_file(b"10 0 R 11 0 R", objects2)
    found2 = appearances_of(data2)
    # Shared states plan still made once (calls == 1), all 6 planned items failed rows.
    assert len(calls) == 1, len(calls)
    _assert_all_failed_rows(found2, 6)


def test_stream_warning_at_kind_lookup_found_in_stream_step():
    # Stream 21's dictionary has a duplicate key: QPDF warns when asked for it.
    data = page_file(
        b"10 0 R 11 0 R",
        {
            10: (
                b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10]"
                b" /AP << /N 21 0 R /R 23 0 R >> >>"
            ),
            11: (b"<< /Type /Annot /Subtype /Widget /Rect [20 0 30 10] /AP << /N 21 0 R >> >>"),
            21: b"<< /Length 0 /BBox [0 0 5 5] /BBox [0 0 8 8] >>\nstream\n\nendstream",
            23: stream(b"clean rollover"),
        },
    )
    found = appearances_of(data)
    # Kind lookup during planning warns on object 21 -> all planned items failed rows.
    _assert_all_failed_rows(found, 3)


def test_limit_checked_before_expanding_shared_states(monkeypatch):
    from pdfacts.backends import qpdf as qpdf_backend

    # 5 annotations sharing one /AP with 7 states -> 35 rows by counting; limit 20.
    states = " ".join(f"/S{i} {30 + i} 0 R" for i in range(7)).encode()
    objects = {20: b"<< /N << " + states + b" >> >>"}
    for i in range(7):
        objects[30 + i] = stream(b"x")
    for i in range(5):
        objects[50 + i] = b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP 20 0 R >>"
    data = page_file(b"50 0 R 51 0 R 52 0 R 53 0 R 54 0 R", objects)
    calls = []
    row_calls = []
    real = qpdf_backend._stream_under_bound
    real_rows = qpdf_backend._planned_stream_rows

    def spy(stream, bound, filters):
        calls.append(1)
        return real(stream, bound, filters)

    def row_spy(*args, **kwargs):
        row_calls.append(1)
        return real_rows(*args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_stream_under_bound", spy)
    monkeypatch.setattr(qpdf_backend, "_planned_stream_rows", row_spy)
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=20)) as document:
        with pytest.raises(pdfacts.LimitExceededError) as raised:
            pdfacts.appearances(document, 0, 100)
    assert raised.value.allowed == 20 and raised.value.found == 35
    assert calls == [] and row_calls == []


@pytest.mark.parametrize("entry", [b"/BBox", b"/Matrix"])
def test_shared_box_or_matrix_object_converted_once_across_streams(monkeypatch, entry):
    """Forty distinct streams share one /BBox (or /Matrix) array object of 5000 numbers."""
    array_obj = b"[" + b"0 " * 5000 + b"]"
    objects = {45: array_obj}
    nums = []
    for i in range(40):
        s_num = 300 + i
        w_num = 60 + i
        nums.append(b"%d 0 R" % w_num)
        entry_part = b"/BBox 45 0 R" if entry == b"/BBox" else b"/Matrix 45 0 R"
        objects[s_num] = stream(b"", entry_part)
        widgets_entry = (
            b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP << /N %d 0 R >> >>" % s_num
        )
        objects[w_num] = widgets_entry
    data = page_file(b" ".join(nums), objects)
    lengths = []
    real = qpdf_backend._converted

    def converted(value, depth, kept):
        found = real(value, depth, kept)
        if found.kind == "array":
            lengths.append(len(found.data))
        return found

    monkeypatch.setattr(qpdf_backend, "_converted", converted)
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 40
    assert all(isinstance(s.bbox if entry == b"/BBox" else s.matrix, Unknown) for s in found)
    assert lengths.count(5000) == 1


def test_shared_subtype_and_state_names_decoded_once(monkeypatch):
    from pdfacts.annotation import appearances as ap_module

    sub_long = b"/" + b"LongSharedSubtypeNameForManyWidgets" * 4
    sub_bytes = sub_long[1:]
    n = 300
    objects = {
        50: sub_long,
        20: stream(b"shared appearance"),
        60: b"<< /N << /Yes 20 0 R /Off 20 0 R >> >>",
    }
    nums = []
    for i in range(n):
        wnum = 100 + i
        nums.append(b"%d 0 R" % wnum)
        objects[wnum] = b"<< /Type /Annot /Subtype 50 0 R /Rect [0 0 10 10] /AP 60 0 R >>"
    data = page_file(b" ".join(nums), objects)
    decode_calls = []
    subtype_calls = []
    real_decode = ap_module.decode_name
    real_subtype_entry = qpdf_backend._subtype_name_entry

    def decode_spy(value):
        decode_calls.append(value)
        return real_decode(value)

    def subtype_spy(value):
        subtype_calls.append(value)
        return real_subtype_entry(value)

    monkeypatch.setattr(ap_module, "decode_name", decode_spy)
    monkeypatch.setattr(qpdf_backend, "_subtype_name_entry", subtype_spy)
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 2 * n
    # One distinct /Subtype text and two distinct state names -> 3 decode_name calls.
    assert len(decode_calls) == 3, len(decode_calls)
    assert len(subtype_calls) == 1, len(subtype_calls)
    assert found[0].state is found[2].state
    assert found[0].annotation.kind == sub_bytes.decode("utf-8")


def test_ref_post_init_refuses_unknown():
    ref_obj = pdfacts.AnnotationRef(
        page_index=0, annotation_index=0, kind="Widget", object_number=5, generation=0
    )
    with pytest.raises(TypeError, match="ref must be an ObjectRef or None"):
        pdfacts.AppearanceStream(
            annotation=ref_obj,
            kind=pdfacts.AppearanceKind.NORMAL,
            state=None,
            ref=Unknown(UNREADABLE, "why"),
            bbox=None,
            matrix=None,
            data=b"",
        )


def test_small_file_many_shared_ap_rows_limit_raises_fast_without_rows(monkeypatch):
    # 100 annotations share one /AP with 100 states -> 10,000 items by counting.
    states = " ".join(f"/S{i:03d} {200 + i} 0 R" for i in range(100)).encode()
    objects = {20: b"<< /N << " + states + b" >> >>"}
    for i in range(100):
        objects[200 + i] = stream(b"")
    for i in range(100):
        objects[100 + i] = b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP 20 0 R >>"
    listed = b" ".join(b"%d 0 R" % (100 + i) for i in range(100))
    data = page_file(listed, objects)
    assert len(data) < 200_000, len(data)

    row_calls = []
    real_rows = qpdf_backend._planned_stream_rows

    def row_spy(*args, **kwargs):
        row_calls.append(1)
        return real_rows(*args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_planned_stream_rows", row_spy)
    t0 = time.monotonic()
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=500)) as document:
        with pytest.raises(pdfacts.LimitExceededError) as raised:
            pdfacts.appearances(document, 0, 1_000_000)
    elapsed = time.monotonic() - t0
    assert raised.value.found == 10_000 and raised.value.allowed == 500
    assert row_calls == []
    assert elapsed < 1.0, elapsed


# --- Review items 1-9 (warning attribution and bounds, red first) ----------------


def W(ap, objects, max_bytes: int = 1000):
    return appearances_of(one_widget_file(b"/AP " + ap, objects), max_bytes)


def test_review_item1_no_main_view_decode_and_bound_and_item_limit(monkeypatch):
    big = flate_stream(b" " * 2_000_000, b"/BBox [0 0 10 10]")
    A = b"<< /Subtype /Text /Rect [0 0 20 20] /AP << /N 20 0 R >> >>"
    data = page_file(b"5 0 R 6 0 R", {5: A, 6: A, 20: big})
    calls = []
    real = qpdf_backend._stream_under_bound

    def spy(stream_obj, bound, filters):
        calls.append(stream_obj.objgen)
        return real(stream_obj, bound, filters)

    def forbidden(*args, **kwargs):
        raise AssertionError("main-view selection/decoding ran")

    monkeypatch.setattr(qpdf_backend, "_stream_under_bound", spy)
    monkeypatch.setattr(qpdf_backend, "_selected_appearance", forbidden)
    monkeypatch.setattr(qpdf_backend, "_appearance", forbidden)
    # max_bytes=0: stream data is refused by the bound; nothing is decoded for data.
    found = appearances_of(data, 0)
    assert isinstance(found, tuple) and len(found) == 2
    assert all(isinstance(s.data, Unknown) and s.data.reason is NOT_READ for s in found)
    # One annotation with N and R: max_items_per_page=1 refuses by items before reading data.
    two = page_file(
        b"5 0 R",
        {
            5: b"<< /Subtype /Widget /Rect [0 0 20 20] /AP << /N 20 0 R /R 21 0 R >> >>",
            20: big,
            21: flate_stream(b"y" * 2_000_000, b"/BBox [0 0 10 10]"),
        },
    )
    calls.clear()
    with pdfacts.open(two, limits=pdfacts.Limits(max_items_per_page=1)) as document:
        with pytest.raises(pdfacts.LimitExceededError) as raised:
            pdfacts.appearances(document, 0, 10_000_000)
    assert (raised.value.limit, raised.value.allowed) == ("max_items_per_page", 1)
    assert calls == []


def test_review_item1_duplicate_bbox_never_warns_in_document_or_v2():
    raw = b"q Q"
    comp = zlib.compress(raw)
    broken_bbox = (
        b"<< /Length %d /Filter /FlateDecode /BBox [0 0 5 5] /BBox [0 0 10 10] >>\n"
        b"stream\n%s\nendstream" % (len(comp), comp)
    )
    A = b"<< /Subtype /Text /Rect [0 0 20 20] /AP << /N 20 0 R >> >>"
    data = page_file(b"5 0 R", {5: A, 20: broken_bbox})
    with pdfacts.open(data) as doc:
        warn_before = list(doc.warnings)
        v2_before = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V2)
        assert isinstance(v2_before, tuple) and v2_before
        ap = pdfacts.appearances(doc, 0, 1000)
        assert isinstance(ap, tuple) and len(ap) == 1
        assert list(doc.warnings) == warn_before
        v2_after = pdfacts.glyphs(doc, 0, rules=pdfacts.TextRules.V2)
        assert isinstance(v2_after, tuple) and v2_after == v2_before


def test_review_item1_shares_only_list_unknown_and_not_annotation_content_unknown():
    # List unknown: /Annots not an array -> same Unknown as annotations().
    d1 = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << >> /Annots 5 >>"
            ),
        },
        1,
    )
    with pdfacts.open(d1) as doc:
        assert pdfacts.appearances(doc, 0, 100) == pdfacts.annotations(doc, 0)

    # Unknown only full annotations() meets (reads annotation /Contents that misreads):
    # on a fresh document appearances() gives the /AP stream and adds no warning.
    d2 = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            b" /Annots [5 0 R] /Contents 9 0 R >>",
            9: stream(b"0 0 m 5 5 l S"),
            5: (
                b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10]"
                b" /Contents 7 0 R /AP << /N 6 0 R >> >>"
            ),
            6: AP_20_BODY,
            7: b"18446744073709551617",
        },
        1,
    )
    with pdfacts.open(d2) as doc:
        warn0 = list(doc.warnings)
        ap_fresh = pdfacts.appearances(doc, 0, 100)
        assert isinstance(ap_fresh, tuple) and len(ap_fresh) == 1
        assert ap_fresh[0].data == DRAWN
        assert list(doc.warnings) == warn0
    with pdfacts.open(d2) as doc:
        ann = pdfacts.annotations(doc, 0)
        assert isinstance(ann, Unknown) and ann.reason is UNREADABLE
        # Once the document's list values are unknown too (lost_a_value set), same Unknown.
        ap_after = pdfacts.appearances(doc, 0, 100)
        assert ap_after == ann


def test_review_item2_states_shared_by_three_kinds_attach_kind():
    ap = b"<< /N 30 0 R /R 30 0 R /D 30 0 R >>"
    objects = {
        30: b"<< /On 21 0 R /Off 20 0 R >>",
        20: stream(b"off-bytes", b"/BBox [0 0 5 5]"),
        21: stream(b"on-bytes", b"/BBox [0 0 6 6]"),
    }
    found = W(ap, objects)
    assert not isinstance(found, Unknown) and len(found) == 6
    assert [s.kind.value for s in found] == ["N", "N", "R", "R", "D", "D"]
    assert [s.state.text for s in found] == ["Off", "On"] * 3
    assert [s.data for s in found] == [b"off-bytes", b"on-bytes"] * 3


def _item3_fanout_pdf(n: int) -> bytes:
    names = " ".join(f"/S{i:05d} 20 0 R" for i in range(n)).encode()
    objects = {20: stream(b"x"), 30: b"<< " + names + b" >>"}
    nums = []
    for i in range(n):
        w = 100 + i
        nums.append(b"%d 0 R" % w)
        objects[w] = b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /AP << /N 30 0 R >> >>"
    return page_file(b" ".join(nums), objects)


def _traced_peak_for_fanout(n: int, limit: int) -> int:
    data = _item3_fanout_pdf(n)
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=limit)) as doc:
        tracemalloc.start()
        try:
            with pytest.raises(pdfacts.LimitExceededError) as raised:
                pdfacts.appearances(doc, 0, 10)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert raised.value.limit == "max_items_per_page"
        assert raised.value.allowed == limit and raised.value.found == n * n
    return peak


def test_review_item3_limit_checked_before_expanding_shared_tuples(monkeypatch):
    row_calls = []
    stream_calls = []
    real_row = qpdf_backend.AppearanceStreamRow
    real_stream = qpdf_backend._stream_under_bound

    def row_spy(*args, **kwargs):
        row_calls.append(1)
        return real_row(*args, **kwargs)

    def stream_spy(*args, **kwargs):
        stream_calls.append(1)
        return real_stream(*args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "AppearanceStreamRow", row_spy)
    monkeypatch.setattr(qpdf_backend, "_stream_under_bound", stream_spy)
    peaks = {n: _traced_peak_for_fanout(n, n) for n in (250, 1000)}
    # Linear in n (one small segment per annotation), not n*n expanded tuples/rows.
    assert peaks[1000] < peaks[250] * 8, peaks
    assert peaks[1000] < 2_500_000, peaks
    assert row_calls == [] and stream_calls == []


def test_review_item3_annotations_reuses_subtype_reading(monkeypatch):
    sub = b"/" + b"A" * 20_000
    n = 200
    objects = {30: sub}
    nums = []
    for i in range(n):
        obj = 50 + i
        nums.append(b"%d 0 R" % obj)
        objects[obj] = b"<< /Type /Annot /Subtype 30 0 R /Rect [0 0 10 10] >>"
    data = page_file(b" ".join(nums), objects)
    calls = []
    real = qpdf_backend._name_bytes

    def spy(name_obj):
        calls.append(1)
        return real(name_obj)

    monkeypatch.setattr(qpdf_backend, "_name_bytes", spy)
    with pdfacts.open(data) as doc:
        listed = pdfacts.annotations(doc, 0)
    assert isinstance(listed, tuple) and len(listed) == n
    assert all(a.ref.kind == "A" * 20_000 for a in listed)
    assert len(calls) == 1, len(calls)


def test_review_item4_damaged_key_no_typeerror_and_long_non_utf8_bounded():
    # Damaged key with stray # used to raise TypeError ('object' object is not iterable).
    found = W(b"<< /N 30 0 R >>", {30: b"<< /#ff#G 20 0 R >>", 20: stream(b"body")})
    _assert_all_failed_rows(found, 1)

    # Valid #FF escape in a 500,000-byte state key: expected raw from construction,
    # decoded data from construction, traced memory far below the old 65.7 MB.
    expected_raw = b"\xff" + b"A" * 500_000
    written_key = b"/#FF" + b"A" * 500_000
    states_pdf = one_widget_file(
        b"/AP << /N << " + written_key + b" 20 0 R >> >>",
        {20: stream(b"long-key stream body", b"/BBox [0 0 10 10]")},
    )
    with pdfacts.open(states_pdf) as doc:
        tracemalloc.start()
        try:
            rows = pdfacts.appearances(doc, 0, 1000)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    assert isinstance(rows, tuple) and len(rows) == 1
    assert rows[0].state is not None and rows[0].state.raw == expected_raw
    assert rows[0].data == b"long-key stream body"
    assert peak < 20_000_000, peak


def test_review_item5_object_stream_broken_sibling_deterministic_both_orders():
    plain = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Annots [%s] >>"
        ),
        5: b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP 30 0 R >>",
        6: b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP 31 0 R >>",
        20: stream(b"stream-twenty-body"),
        21: stream(b"stream-twenty-one-body"),
    }
    compressed = [(30, b"<< /N 20 0 R >>"), (31, b"<< /N 20 0 R /N 21 0 R >>")]
    by_object = {}
    for order in (b"5 0 R 6 0 R", b"6 0 R 5 0 R"):
        objects = {k: (v % order if k == 3 else v) for k, v in plain.items()}
        pdf_bytes = build_with_object_stream(objects, compressed, {30: 0, 31: 1}, 1)
        with pdfacts.open(pdf_bytes) as doc:
            warn0 = list(doc.warnings)
            found = pdfacts.appearances(doc, 0, 1000)
            assert list(doc.warnings) == warn0
        assert not isinstance(found, Unknown) and len(found) == 2
        assert all(s.data != b"stream-twenty-one-body" for s in found)
        assert all(s.data != b"stream-twenty-body" for s in found)
        assert all(isinstance(s.data, Unknown) and s.data.reason is UNREADABLE for s in found)
        for s in found:
            by_object.setdefault(s.annotation.object_number, []).append((s.kind, s.data))
    # Both annotations get the exact same outcome in both /Annots orders.
    assert by_object[5][0] == by_object[5][1]
    assert by_object[6][0] == by_object[6][1]


def test_review_item6_container_and_child_warnings_and_broken_null():
    s20 = b"<< /Length 30 0 R >>\nstream\nfoo\nendstream"
    ap = b"<< /N << /A 20 0 R /B 21 0 R >> /R 20 0 R >>"
    objects = {20: s20, 21: stream(b"goodB", b"/BBox [0 0 7 7]"), 30: b"3 junk"}
    data = one_widget_file(b"/AP " + ap, objects)
    with pdfacts.open(data) as doc:
        warn0 = list(doc.warnings)
        found = pdfacts.appearances(doc, 0, 1000)
        assert list(doc.warnings) == warn0
    # Container/child warnings during planning -> every planned item failed row.
    _assert_all_failed_rows(found, 3)

    # /N 30 0 R whose object 30 fails to parse during planning -> both planned items failed rows.
    broken_n = W(
        b"<< /N 30 0 R /R 20 0 R >>", {30: b"]", 20: stream(b"cleanR", b"/BBox [0 0 8 8]")}
    )
    _assert_all_failed_rows(broken_n, 2)


def test_review_item7_filter_cache_belongs_to_its_view():
    payload20 = b"0 0 m 11 0 l S"
    payload21 = b"0 0 m 12 0 l S"
    s20 = stream(zlib.compress(payload20), b"/Filter 30 0 R")
    s21 = stream(zlib.compress(payload21), b"/Filter 30 0 R")
    found = W(
        b"<< /N 20 0 R /R 21 0 R >>",
        {20: s20, 21: s21, 30: b"[31 0 R]", 31: b"/FlateDecode junk"},
    )
    assert not isinstance(found, Unknown) and len(found) == 2
    for row in found:
        assert isinstance(row.data, Unknown) and row.data.reason is UNREADABLE
        assert row.data != payload20 and row.data != payload21


def test_review_item8_constructor_invariants_and_no_length_or_sha():
    ref_obj = pdfacts.AnnotationRef(
        page_index=0, annotation_index=0, kind="Widget", object_number=5, generation=0
    )
    stream_ref = ObjectRef(object_number=20, generation=0)
    unread = Unknown(UNREADABLE, "u")
    base = {
        "annotation": ref_obj,
        "kind": pdfacts.AppearanceKind.NORMAL,
        "state": None,
        "ref": stream_ref,
        "bbox": BBOX_20,
        "matrix": MATRIX_20,
        "data": b"x",
    }
    invalid_cases = [
        {**base, "ref": None, "bbox": None, "matrix": None, "data": b"x"},
        {**base, "ref": None, "bbox": BBOX_20, "data": unread},
        {**base, "ref": None, "matrix": MATRIX_20, "data": unread},
        {**base, "kind": None, "state": decode_name(b"Off"), "ref": None, "data": unread},
        {**base, "kind": None, "state": None, "ref": stream_ref, "data": unread},
    ]
    for kwargs in invalid_cases:
        with pytest.raises(ValueError):
            pdfacts.AppearanceStream(**kwargs)
    valid_cases = [
        {**base, "kind": None, "ref": None, "bbox": None, "matrix": None, "data": unread},
        {
            **base,
            "state": decode_name(b"Yes"),
            "ref": None,
            "bbox": None,
            "matrix": None,
            "data": unread,
        },
        {**base, "state": None, "bbox": None, "matrix": None, "data": unread},
        dict(base),
    ]
    for kwargs in valid_cases:
        made = pdfacts.AppearanceStream(**kwargs)
        assert not hasattr(made, "length") and not hasattr(made, "sha256")


def test_annotation_ref_qualified_when_widgets_withholds_number():
    data = page_file(
        b"5 0 R",
        {
            5: (
                b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w) /Rect [0 0 10 10]"
                b" /F 4294967297 /AP << /N 20 0 R >> >>"
            ),
            20: AP_20_BODY,
        },
    )
    with pdfacts.open(data) as doc:
        ws = pdfacts.widgets(doc, 0)
        found = pdfacts.appearances(doc, 0, 100)
    assert isinstance(ws, tuple) and len(ws) == 1
    assert isinstance(ws[0].ref.object_number, Unknown)
    assert isinstance(found, tuple) and len(found) == 1
    assert found[0].annotation.object_number == 5 and found[0].annotation.generation == 0
    assert found[0].data == DRAWN


# --- Review round 3 items 1-5 (tri-state absent / failed / value, red first) -----


def test_review3_item1_failed_annots_read_is_not_none_uses_checked_list():
    # Lead's case: page /Resources << >> /Annots [5 0 R] /Other /x#G;
    # 5 a /Text annotation with a clean /N stream holding b'foo'.
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << >> /Annots [5 0 R] /Other /x#G >>"
            ),
            5: b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N 10 0 R >> >>",
            10: stream(b"foo", b"/BBox [0 0 10 10]"),
        },
        1,
    )
    for order in ("appearances-first", "annotations-first"):
        with pdfacts.open(data) as doc:
            warn0 = list(doc.warnings)
            if order == "appearances-first":
                ap1 = pdfacts.appearances(doc, 0, 1000)
                assert list(doc.warnings) == warn0
                ann = pdfacts.annotations(doc, 0)
            else:
                ann = pdfacts.annotations(doc, 0)
                ap1 = pdfacts.appearances(doc, 0, 1000)
                assert list(doc.warnings) == warn0
        # Page's /x#G warning occurs while resolving the page in planning -> the one
        # planned item is the documented failed row (page's warning alone suffices).
        assert isinstance(ap1, tuple) and len(ap1) == 1, (order, ap1)
        row = ap1[0]
        assert row.annotation.kind == "Text"
        assert row.kind is None and row.state is None
        assert row.ref is None and row.bbox is None and row.matrix is None
        assert row.data == _FAIL_UNREAD_DATA
        # annotations() also sees the appearance (object 10).
        assert isinstance(ann, tuple) and len(ann) == 1
        assert ann[0].appearance == pdfacts.AnnotationAppearance(
            ref=ObjectRef(object_number=10, generation=0), bbox=Rect(0, 0, 10, 10), matrix=None
        ) or (
            isinstance(ann[0].appearance, pdfacts.AnnotationAppearance)
            and ann[0].appearance.ref == ObjectRef(object_number=10, generation=0)
        )


def _f2a_pdf(clean_first: bool) -> bytes:
    objects = {}
    for i in range(8):
        objects[50 + i] = (
            b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10]"
            b" /AP << /N %d 0 R /N %d 0 R >> >>" % (20 + i, 40 + i)
        )
        objects[20 + i] = stream(b"first-%d" % i)
        objects[40 + i] = stream(b"second-%d" % i)
    objects[60] = stream(b"clean-N")
    objects[70] = b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N 60 0 R >> >>"
    bad_list = b" ".join(b"%d 0 R" % (50 + i) for i in range(8))
    listed = (b"70 0 R " + bad_list) if clean_first else (bad_list + b" 70 0 R")
    return page_file(listed, objects)


def test_review3_item2_views_spent_repeating_n_orders_same_whole_unknown():
    results = []
    for clean_first in (False, True):
        with pdfacts.open(_f2a_pdf(clean_first)) as doc:
            first = pdfacts.appearances(doc, 0, 1000)
            second = pdfacts.appearances(doc, 0, 1000)
        assert isinstance(first, Unknown) and first.reason is UNREADABLE
        assert first.detail == qpdf_backend._AP_SPENT and "views" in first.detail
        assert second == first  # same answer on every call
        results.append(first)
    assert results[0] == results[1]


def test_review3_item2_views_spent_no_invented_r_and_d_kinds():
    objects = {}
    for i in range(8):
        objects[80 + i] = (
            b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N %d 0 R >> >>" % (90 + i)
        )
        objects[90 + i] = b"]"
    listed = b" ".join(b"%d 0 R" % (80 + i) for i in range(8))
    with pdfacts.open(page_file(listed, objects)) as doc:
        found = pdfacts.appearances(doc, 0, 1000)
    assert isinstance(found, Unknown) and found.reason is UNREADABLE
    assert found.detail == qpdf_backend._AP_SPENT


def test_review3_item2_views_spent_during_stream_reads_whole_unknown():
    # Planning stays silent (clean stream dicts); >8 stream reads warn on
    # broken /BBox objects and spend the call's views.
    objects = {}
    listed_parts = []
    for i in range(12):
        a, s, b = 30 + i, 60 + i, 90 + i
        listed_parts.append(b"%d 0 R" % a)
        objects[a] = b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N %d 0 R >> >>" % s
        objects[s] = stream(b"body %d" % i, b"/BBox %d 0 R" % b)
        objects[b] = b"18446744073709551617"
    data = page_file(b" ".join(listed_parts), objects)
    with pdfacts.open(data) as doc:
        found = pdfacts.appearances(doc, 0, 10000)
    assert isinstance(found, Unknown) and found.reason is UNREADABLE
    assert found.detail == qpdf_backend._AP_SPENT


def test_review3_item4_stream_step_warning_gives_no_ref_or_geometry():
    # Five broken /BBox objects: stream steps warn (fewer than BOUND so no _SPENT);
    # clean siblings keep their bytes.
    objects = {}
    listed_parts = []
    for i in range(5):
        a, s, b = 30 + i, 60 + i, 90 + i
        listed_parts.append(b"%d 0 R" % a)
        objects[a] = b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N %d 0 R >> >>" % s
        objects[s] = stream(b"body %d" % i, b"/BBox %d 0 R" % b)
        objects[b] = b"18446744073709551617"
    objects[50] = b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N 70 0 R >> >>"
    objects[70] = stream(b"clean sibling stream", b"/BBox [0 0 6 6]")
    listed_parts.append(b"50 0 R")
    data = page_file(b" ".join(listed_parts), objects)
    found = appearances_of(data, 10000)
    assert not isinstance(found, Unknown) and len(found) == 6
    broken_rows, clean_row = found[:5], found[5]
    for row in broken_rows:
        assert isinstance(row.data, Unknown) and row.data.reason is UNREADABLE
        assert row.ref is None and row.bbox is None and row.matrix is None
    assert clean_row.data == b"clean sibling stream" and clean_row.ref == ObjectRef(
        object_number=70, generation=0
    )


@pytest.mark.parametrize(
    "x_entry",
    [b"/X null", b"/X 40 0 R"],
    ids=["X-null", "X-dangling"],
)
def test_review3_item3_null_or_dangling_sibling_absent_only_broken_unreadable(x_entry):
    # /N << /Good 10 0 R /X ... /Bad 12 0 R >>; 12 holds "]".
    ap = b"/AP << /N << /Good 10 0 R " + x_entry + b" /Bad 12 0 R >> >>"
    objects = {30: b"<< >>", 10: stream(b"good10"), 12: b"]"}
    data = page_file(
        b"5 0 R", {5: b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] " + ap + b" >>", **objects}
    )
    found = appearances_of(data)
    # /X null or dangling stays absent in the plan (2 planned items for Bad and Good);
    # planning warning on Bad gives both items the failed row under task-177 rule.
    _assert_all_failed_rows(found, 2)


@pytest.mark.parametrize(
    "body12",
    [b"42 junk", b"<< /A 1 /A 2 >>"],
    ids=["int-trailing-junk", "dict-dup-key"],
)
def test_review3_item4_warned_nonstream_object_gives_no_ref_for_all(body12):
    ap = b"<< /N << /Y 12 0 R /X 10 0 R >> /D 12 0 R >>"
    objects = {
        5: b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP " + ap + b" >>",
        10: stream(b"clean10"),
        12: body12,
    }
    data = page_file(b"5 0 R", objects)
    found = appearances_of(data)
    # Object 12 warning in planning gives all 3 planned items the failed row (no refs).
    _assert_all_failed_rows(found, 3)


def _item5_direct_repeated_pdf(n_places: int, n_states: int) -> bytes:
    states = b" ".join(b"/S%d %d 0 R" % (i, 300 + i) for i in range(n_states))
    objects = {300 + i: stream(b"") for i in range(n_states)}
    objects[5] = (
        b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N << " + states + b" >> >> >>"
    )
    listed = b" ".join(b"5 0 R" for _ in range(n_places))
    return page_file(listed, objects)


def test_review3_item5_direct_subtree_keyed_by_owner_before_refusal(monkeypatch):
    calls = []
    real_names = qpdf_backend._names_in

    def spy(*args, **kwargs):
        calls.append(1)
        return real_names(*args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_names_in", spy)
    # 450 places x 450 states = 202,500 items: limit 100,000 refuses BEFORE rows are built,
    # and planning must key the direct subtree by its nearest indirect owner (annotation 5).
    data = _item5_direct_repeated_pdf(450, 450)
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=100_000)) as doc:
        tracemalloc.start()
        try:
            with pytest.raises(pdfacts.LimitExceededError):
                pdfacts.appearances(doc, 0, 1000)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    assert len(calls) == 1, len(calls)
    assert peak < 15_000_000, peak


def test_review3_item5_repeated_annotation_rows_correct_and_planned_once(monkeypatch):
    calls = []
    real_names = qpdf_backend._names_in

    def spy(*args, **kwargs):
        calls.append(1)
        return real_names(*args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_names_in", spy)
    data = _item5_direct_repeated_pdf(450, 3)
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=10_000)) as doc:
        found = pdfacts.appearances(doc, 0, 1000)
    assert isinstance(found, tuple) and len(found) == 450 * 3
    assert len(calls) == 1, len(calls)
    assert all(s.data == b"" for s in found)
    assert all(s.ref == ObjectRef(object_number=300, generation=0) for s in found[0::3])
    # Each /Annots place lists its own annotation index; all three states appear per place.
    assert sorted(s.annotation.annotation_index for s in found) == sorted(
        i for i in range(450) for _ in range(3)
    )


# --- Review 4 findings (fd7ce99): failed entries, shared broken state objects, view budget ---

_FAIL_UNREAD_DATA = Unknown(UNREADABLE, _AP_WARNED)


def _assert_all_failed_rows(found, n: int):
    # Documented failed row when QPDF warns during appearance planning (task-177):
    # kind, state, ref, bbox and matrix all None, data Unknown unreadable.
    assert isinstance(found, tuple) and len(found) == n, (n, found)
    for row in found:
        assert row.kind is None and row.state is None, row
        assert row.ref is None and row.bbox is None and row.matrix is None, row
        assert row.data == _FAIL_UNREAD_DATA, row.data


@pytest.mark.parametrize("call_order", ["appearances-first", "annotations-first"])
@pytest.mark.parametrize(
    "annots, objects",
    [
        pytest.param(b"5 0 R", {5: b"]"}, id="entry-object-close-bracket"),
        pytest.param(b"5 0 R", {5: b"42 junk"}, id="entry-object-int-junk"),
        pytest.param(
            b"5 0 R",
            {
                5: b"<< /Type /Annot /Subtype 12 0 R /AP << /N 20 0 R >> >>",
                12: b"]",
                20: stream(b"hello"),
            },
            id="subtype-object-close-bracket",
        ),
        pytest.param(
            b"5 0 R 6 0 R",
            {
                5: b"]",
                6: b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N 20 0 R >> >>",
                20: stream(b"hi"),
            },
            id="broken-then-valid-annotation",
        ),
        pytest.param(
            b"6 0 R 5 0 R",
            {
                5: b"]",
                6: b"<< /Type /Annot /Subtype /Text /Rect [0 0 10 10] /AP << /N 20 0 R >> >>",
                20: stream(b"hi"),
            },
            id="valid-then-broken-annotation",
        ),
    ],
)
def test_review4_item1_warned_entry_without_ref_is_not_dropped(annots, objects, call_order):
    # What was written: an /Annots entry (or its /Subtype) whose object QPDF resolves
    # as null/int with a warning. No AnnotationRef with subtype name can be made for
    # it, so appearances() must not give () nor only the valid sibling's rows.
    data = page_file(annots, objects)
    with pdfacts.open(data) as doc:
        warn0 = list(doc.warnings)
        if call_order == "appearances-first":
            found = pdfacts.appearances(doc, 0, 100)
            assert list(doc.warnings) == warn0
            ann = pdfacts.annotations(doc, 0)
        else:
            ann = pdfacts.annotations(doc, 0)
            warn_after_ann = list(doc.warnings)
            found = pdfacts.appearances(doc, 0, 100)
            assert list(doc.warnings) == warn_after_ann
    assert isinstance(ann, Unknown) and ann.reason is UNREADABLE, ann
    assert isinstance(found, Unknown), found
    assert found.reason is UNREADABLE, found
    assert found.detail in (
        _AP_WARNED,
        "QPDF warns that it mis-read an object of the file",
    ), found


def test_review4_item1_warned_entry_with_usable_subtype_keeps_item_level_unknown():
    # Guard for scope: where entry reading warned (here a duplicate /Type key in
    # annotation 5) but entry is a dictionary with /Subtype /Text, AnnotationRef is
    # still made (kind 'Text', object 5) and one failed item is given for that entry.
    data = page_file(
        b"5 0 R",
        {
            5: (
                b"<< /Type /Annot /Type /Annot /Subtype /Text /Rect [0 0 10 10]"
                b" /AP << /N 20 0 R >> /F 4 >>"
            ),
            20: stream(b"ok"),
        },
    )
    found = appearances_of(data)
    assert isinstance(found, tuple) and len(found) == 1, found
    s = found[0]
    assert s.annotation.object_number == 5 and s.annotation.kind == "Text", s.annotation
    assert s.kind is None and s.state is None, s
    assert s.ref is None and s.bbox is None and s.matrix is None
    assert s.data == _FAIL_UNREAD_DATA, s.data


@pytest.mark.parametrize("body", [b"]", b"42 junk"], ids=["close-bracket", "int-trailing-junk"])
@pytest.mark.parametrize(
    "state_keys", [b"/A 12 0 R /B 12 0 R", b"/B 12 0 R /A 12 0 R"], ids=["AB", "BA"]
)
def test_review4_item2_states_sharing_broken_object_all_unreadable(body, state_keys):
    data = one_widget_file(b"/AP << /N << " + state_keys + b" >> >>", {12: body})
    found = appearances_of(data)
    _assert_all_failed_rows(found, 2)

    # Two failed items, so max_items_per_page=1 refuses before building rows.
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=1)) as doc:
        with pytest.raises(pdfacts.LimitExceededError) as exc:
            pdfacts.appearances(doc, 0, 100)
    assert exc.value.limit == "max_items_per_page" and exc.value.found == 2, exc.value


def test_review4_item2_planning_warning_all_planned_items_failed():
    # Page-level planning rule: a warning while planning leaves every planned
    # item of the page failed, including clean sibling /B and null/dangling
    # entries after them (intermediate plan is for counting only).
    # Construction: /A broken 12, clean /B 10 (good10), /C null, /D dangling 40,
    # /E broken 12, /F int 5 -> 4 planned items (/C and /D absent, not planned).
    data = one_widget_file(
        b"/AP << /N << /A 12 0 R /B 10 0 R /C null /D 40 0 R /E 12 0 R /F 5 >> >>",
        {10: stream(b"good10"), 12: b"]"},
    )
    found = appearances_of(data)
    _assert_all_failed_rows(found, 4)
    assert all(r.annotation.object_number == 5 and r.annotation.kind == "Widget" for r in found), (
        found
    )
    assert [r.annotation.annotation_index for r in found] == [0, 0, 0, 0], found
    assert all(r.data != b"good10" for r in found), found


def test_review4_item2_broken_sibling_last_all_planned_items_failed():
    # /Z 12 0 R broken sorts last: clean stream /A, literal null /B, dangling /C
    # all read in a warning-free view before /Z warns.
    data = one_widget_file(
        b"/AP << /N << /A 10 0 R /B null /C 40 0 R /Z 12 0 R >> >>",
        {10: stream(b"good10"), 12: b"42 junk"},
    )
    found = appearances_of(data)
    _assert_all_failed_rows(found, 2)


def _review4_item3_objects(broken_indices):
    obj = {}
    for i in range(9):
        obj[10 + i] = b"<< /Subtype /Text /Rect [0 0 10 10] /AP << /N %d 0 R >> >>" % (30 + i)
        obj[30 + i] = stream(b"x", b"/BBox 50 0 R" if i in broken_indices else b"/BBox [0 0 1 1]")
    obj[50] = b"]"
    return obj


@pytest.mark.parametrize(
    "order",
    [
        pytest.param(list(range(9)), id="clean-first"),
        pytest.param(list(reversed(range(9))), id="clean-last"),
        pytest.param([8, 0, 7, 1, 6, 2, 5, 3, 4], id="clean-fourth"),
        pytest.param([3, 1, 0, 5, 7, 8, 6, 4, 2], id="clean-third"),
    ],
)
def test_review4_item3_eight_warned_streams_plus_one_clean_independent_of_order(order):
    obj = _review4_item3_objects(set(range(1, 9)))
    data = page_file(b" ".join(b"%d 0 R" % (10 + i) for i in order), obj)
    found = appearances_of(data)
    assert isinstance(found, tuple) and len(found) == 9, found
    assert [s.annotation.annotation_index for s in found] == list(range(9))
    assert [s.annotation.object_number for s in found] == [10 + i for i in order]
    by_i = {s.annotation.object_number - 10: s for s in found}
    clean_s = by_i[0]
    assert clean_s.data == b"x" and clean_s.ref == ObjectRef(object_number=30, generation=0)
    assert clean_s.bbox == Rect(0, 0, 1, 1) and clean_s.matrix is None
    for i in range(1, 9):
        s = by_i[i]
        assert s.data == _FAIL_UNREAD_DATA, (i, s)
        assert s.ref is None and s.bbox is None and s.matrix is None


@pytest.mark.parametrize(
    "order",
    [
        pytest.param(list(range(9)), id="0-to-8"),
        pytest.param(list(reversed(range(9))), id="8-to-0"),
        pytest.param([4, 0, 8, 1, 7, 2, 6, 3, 5], id="shuffled"),
    ],
)
def test_review4_item3_nine_warned_streams_spent_whole_unknown_in_all_orders(order):
    obj = _review4_item3_objects(set(range(9)))
    data = page_file(b" ".join(b"%d 0 R" % (10 + i) for i in order), obj)
    found = appearances_of(data)
    assert isinstance(found, Unknown), found
    assert found.reason is UNREADABLE and found.detail == qpdf_backend._AP_SPENT, found


def test_appearances_checks_deadline_even_when_page_already_loaded(clock):
    # Nonblocking review note: deadline_seconds is checked even where pages[0]
    # was already loaded before the deadline passed.
    now = [0.0]
    clock(lambda: now[0])
    data = one_widget_file(b"/AP << /N 20 0 R >>")
    with pdfacts.open(data, limits=pdfacts.Limits(deadline_seconds=1)) as doc:
        _ = doc.pages[0]
        now[0] = 2.0
        with pytest.raises(pdfacts.LimitExceededError) as exc:
            pdfacts.appearances(doc, 0, 100)
    assert exc.value.limit == "deadline_seconds", exc.value


def test_review4_nonblocking_flate_data_failure_keeps_ref_and_bbox():
    # Nonblocking review note pinned in a test too: a stream whose QPDF step is
    # silent but whose Flate data is damaged keeps ref and BBox and gives data
    # Unknown(unreadable); the bound counts decoded bytes returned.
    bad_flate = stream(b"bad", b"/Filter /FlateDecode /BBox [0 0 1 1]")
    data = one_widget_file(b"/AP << /N 20 0 R >>", {20: bad_flate})
    found = appearances_of(data)
    assert isinstance(found, tuple) and len(found) == 1, found
    s = found[0]
    assert s.ref == ObjectRef(object_number=20, generation=0), s.ref
    assert s.bbox == Rect(0, 0, 1, 1), s.bbox
    assert isinstance(s.data, Unknown) and s.data.reason is UNREADABLE, s.data


# --- Review round 5 (at c47199e, after merge of main): four findings + doc edges -------


def _canon_rows(found, original_index_of_place: list[int]):
    """Map rows of a permuted /Annots back to original item positions, comparable."""
    if isinstance(found, Unknown):
        return found
    out = []
    for item in found:
        place = item.annotation.annotation_index
        orig = original_index_of_place[place]
        aref = dataclasses.replace(item.annotation, annotation_index=orig)
        out.append(dataclasses.replace(item, annotation=aref))
    return tuple(
        sorted(
            out,
            key=lambda it: (
                it.annotation.annotation_index,
                repr(it.kind),
                repr(it.state),
                repr(it.data),
            ),
        )
    )


def test_r5_finding1_reviewer_9_entries_permutations_give_same_outcome():
    bad = b"<< /Subtype /Text /AP << /D 50 0 R >> >>"
    good = b"<< /Subtype /Text >>"
    # Baseline order: good first, then 8 bad. Original item indices in baseline.
    import random

    base_items = [good] + [bad] * 8
    base_data = page_file(b" ".join(base_items), {50: b"]"})
    with pdfacts.open(base_data) as doc:
        base = pdfacts.appearances(doc, 0, 1000)
    assert isinstance(base, tuple)
    # From construction: good has no /AP (no rows); each of the 8 bad has /D -> 50 0 R
    # whose object 50 is `]` warns during planning: each gives one failed item.
    assert len(base) == 8, base

    for it in base:
        # Broken /D object warns during planning -> documented failed row per item.
        assert it.kind is None and it.state is None
        assert it.ref is None and it.bbox is None and it.matrix is None
        assert isinstance(it.data, Unknown) and it.data.reason is UnknownReason.UNREADABLE

    base_canon = _canon_rows(base, list(range(9)))
    rng = random.Random(1925)
    perms = [list(range(9)), list(reversed(range(9)))]
    # All 9 rotations too.
    for k in range(1, 9):
        perms.append(list(range(k, 9)) + list(range(k)))
    # Seeded sample of 50 permutations of the 9 entries (distinct permutations).
    seen = {tuple(p) for p in perms}
    while len(seen) < 60:
        p = list(range(9))
        rng.shuffle(p)
        seen.add(tuple(p))
    for perm in sorted(seen):
        items = [base_items[i] for i in perm]
        data = page_file(b" ".join(items), {50: b"]"})
        with pdfacts.open(data) as doc:
            r1 = pdfacts.appearances(doc, 0, 1000)
            r2 = pdfacts.appearances(doc, 0, 1000)
        assert r1 == r2, f"repeat call differs for perm {perm}"
        assert _canon_rows(r1, perm) == base_canon, f"perm {perm}: {_canon_rows(r1, perm)!r}"


def test_r5_finding1_distinct_direct_annotations_all_permutations_agree():
    # Four distinct direct annotations with different /AP shapes and warning profiles.
    items = [
        b"<< /Subtype /Text /AP << /D 50 0 R >> >>",  # /D -> broken 50
        b"<< /Subtype /Text /AP << /N 20 0 R >> >>",  # /N -> good stream 20
        b"<< /Subtype /Text >>",  # no /AP
        b"<< /Subtype /Text /AP << /N << /Yes 20 0 R /No 51 0 R >> >> >>",  # states, /No broken 51
    ]
    objects = {20: AP_20_BODY, 50: b"]", 51: b"]"}
    base_data = page_file(b" ".join(items), objects)
    with pdfacts.open(base_data) as doc:
        base = pdfacts.appearances(doc, 0, 1000)
    assert isinstance(base, tuple), base
    base_canon = _canon_rows(base, [0, 1, 2, 3])
    import itertools

    for perm in itertools.permutations(range(4)):
        p = list(perm)
        data = page_file(b" ".join(items[i] for i in p), objects)
        with pdfacts.open(data) as doc:
            r1 = pdfacts.appearances(doc, 0, 1000)
            r2 = pdfacts.appearances(doc, 0, 1000)
        assert r1 == r2, f"repeat differs for {perm}"
        assert _canon_rows(r1, p) == base_canon, f"permutation {perm} differs"


@pytest.mark.parametrize(
    "bval, extra, n",
    [
        pytest.param(b"20 0 R", b"", 2, id="clean20-no-page-extra"),
        pytest.param(b"20 0 R", b" /Weird# 1", 1, id="clean20-page-weird"),
        pytest.param(b"null", b"", 1, id="null-no-page-extra"),
        pytest.param(b"null", b" /Weird# 1", 1, id="null-page-weird"),
        pytest.param(b"99 0 R", b"", 1, id="dangling-no-page-extra"),
        pytest.param(b"99 0 R", b" /Weird# 1", 1, id="dangling-page-weird"),
    ],
)
def test_r5_finding2_page_warning_not_blamed_on_siblings_or_absent(bval, extra, n):
    # Task-177 rule: whether page /Weird# is present or not, broken /A 12 warns
    # during planning and EVERY planned item of the page has the failed row.
    annots = b"<< /Subtype /Text /AP << /N << /A 12 0 R /B " + bval + b" >> >> >>"
    d = page_file(annots, {12: b"]", 20: AP_20_BODY}, page_extra=extra)
    with pdfacts.open(d) as doc:
        r1 = pdfacts.appearances(doc, 0, 1000)
        r2 = pdfacts.appearances(doc, 0, 1000)
    assert r1 == r2
    _assert_all_failed_rows(r1, n)


def test_r5_finding2_clean_first_state_not_hurt_by_page_warning_or_broken_sibling():
    # Broken sibling /B 12 warns during planning -> failed states plan gives one
    # documented failed row for the kind (task-177 planning warning rule).
    annots = b"<< /Subtype /Text /AP << /N << /A 20 0 R /B 12 0 R >> >> >>"
    d = page_file(annots, {12: b"]", 20: AP_20_BODY}, page_extra=b" /Weird# 1")
    with pdfacts.open(d) as doc:
        found = pdfacts.appearances(doc, 0, 1000)
    _assert_all_failed_rows(found, 1)


def test_r5_finding3_stream_memory_linear_and_spent_unknown():
    peaks = {}
    for n in (100, 300, 600):
        states = b" ".join(b"/S%d %d 0 R" % (i, 20 + i % 9) for i in range(n))
        d = page_file(
            b"5 0 R " * n,
            {
                5: b"<< /Subtype /Text /AP << /N << " + states + b" >> >> >>",
                50: b"]",
                **{i: stream(b"x", b"/BBox 50 0 R") for i in range(20, 29)},
            },
        )
        with pdfacts.open(d) as doc:
            assert len(d) >= 0
            tracemalloc.start()
            try:
                found = pdfacts.appearances(doc, 0, 10)
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        # Convention: where views run out, whole call is Unknown unreadable saying so.
        assert isinstance(found, Unknown) and found.reason is UnknownReason.UNREADABLE, (n, found)
        assert "quiet views" in found.detail and "spent" in found.detail
        peaks[n] = peak
    # Pre-fix peaks were 0.94 / 7.99 / 31.83 MB; with no product built up front all stay tiny.
    assert peaks[600] < 4_000_000, f"peak memory grew superlinearly: {peaks}"


def test_r5_finding4_docstring_states_unknown_reasons_and_behaviour_matches():
    doc = pdfacts.appearances.__doc__ or ""
    assert "invalid-in-file" in doc, doc
    assert "engines-disagree" in doc, doc
    # From construction: /Annots 42 is not an array -> invalid-in-file, as annotations().
    d = page_file(b"", {}, page_extra=b" /Annots 42")
    with pdfacts.open(d) as doc_obj:
        found = pdfacts.appearances(doc_obj, 0, 10)
        ann = pdfacts.annotations(doc_obj, 0)
    assert isinstance(found, Unknown) and found.reason is UnknownReason.INVALID
    assert isinstance(ann, Unknown) and ann.reason is found.reason and ann.detail == found.detail


def test_r5_doc_edge_pins_empty_key_bbox_matrix_and_shared_bound():
    # Empty state key `/` is Name(raw=b''), not None; #00 key gives None.
    r = appearances_of(one_widget_file(b"/AP << /N << / 20 0 R >> >>"))
    assert isinstance(r, tuple) and len(r) == 1
    assert r[0].state is not None and r[0].state == Name(
        raw=b"", text="", encoding=NameEncoding.UTF8
    ), r[0].state
    r2 = appearances_of(one_widget_file(b"/AP << /N << /A#00B 20 0 R >> >>"))
    assert isinstance(r2, tuple) and len(r2) == 1 and r2[0].state is None

    # Absent /BBox and /Matrix give None with a known ref; max_bytes counts each
    # distinct stream once so /N and /R naming one 3-byte stream both get 3 bytes.
    body = stream(b"abc")
    d = page_file(b"<< /Subtype /Text /AP << /N 20 0 R /R 20 0 R >> >>", {20: body})
    rows = appearances_of(d, max_bytes=3)
    assert isinstance(rows, tuple) and len(rows) == 2
    for row in rows:
        assert row.ref == ObjectRef(object_number=20, generation=0)
        assert row.bbox is None and row.matrix is None
        assert row.data == b"abc"


# --- Review task 154 (#192 round 6): positional fallback, shared /AP, docs ----


def _assert_eight_failed_rows(found, order, bad):
    # Task-177 planning-warning rule: the broken /D object warns during planning,
    # so every planned item of the page is the documented failed row (kind, state,
    # ref, bbox, matrix all None; data unreadable). Planned places stay the 8 /D
    # entries in /Annots order.
    bad_places = [i for i, x in enumerate(order) if x == bad]
    assert isinstance(found, tuple) and len(found) == len(bad_places), found
    assert [it.annotation.annotation_index for it in found] == bad_places
    for it in found:
        assert it.annotation.kind == "Text"
        assert it.kind is None and it.state is None
        assert it.ref is None and it.bbox is None and it.matrix is None
        assert isinstance(it.data, Unknown) and it.data.reason is UnknownReason.UNREADABLE


def test_r6_finding1_annots_escaped_key_is_content_keyed_and_order_independent():
    bad = b"<< /Subtype /Text /AP << /D 50 0 R >> >>"
    good = b"<< /Subtype /Text >>"
    # Construction: 8 direct annotations with /D 50 0 R (object 50 is `]`, warned on
    # resolution) each give one DOWN failed item, and the no-/AP entry gives none.
    # Items follow /Annots order so item positions are the `bad` places in `order`.
    for order in ([good] + [bad] * 8, [bad] * 8 + [good], [bad, good] + [bad] * 7):
        data = page_file(b"", {50: b"]"}, page_extra=b" /Ann#6fts [" + b" ".join(order) + b"]")
        with pdfacts.open(data) as doc:
            w0 = list(doc.warnings)
            r1 = pdfacts.appearances(doc, 0, 1000)
            r2 = pdfacts.appearances(doc, 0, 1000)
            assert list(doc.warnings) == w0
        assert r1 == r2
        _assert_eight_failed_rows(r1, order, bad)


def test_r6_finding1_indirect_annots_in_objstm_is_content_keyed_and_order_independent():
    bad = b"<< /Subtype /Text /AP << /D 50 0 R >> >>"
    good = b"<< /Subtype /Text >>"
    # Construction: same 9 entries, but the /Annots array itself (object 10) is
    # compressed inside object stream 7 and named by indirect reference from page 3.
    for order in ([good] + [bad] * 8, [bad] * 8 + [good]):
        arr = b"[" + b" ".join(order) + b"]"
        data = build_with_object_stream(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                3: (
                    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                    b" /Resources << >> /Annots 10 0 R >>"
                ),
                50: b"]",
            },
            [(10, arr)],
            {10: 0},
            1,
        )
        with pdfacts.open(data) as doc:
            w0 = list(doc.warnings)
            r1 = pdfacts.appearances(doc, 0, 1000)
            r2 = pdfacts.appearances(doc, 0, 1000)
            assert list(doc.warnings) == w0
        assert r1 == r2
        _assert_eight_failed_rows(r1, order, bad)


def test_r6_finding1_duplicate_raw_annots_never_bound_by_first_key_and_length():
    arr1 = b" ".join([b"<< /Subtype /Text /AP << /N 20 0 R >> >>"] * 2)
    arr2 = b" ".join([b"<< /Subtype /Text /AP << /N 20 0 R /R 20 0 R >> >>"] * 2)
    data = page_file(
        b"", {20: AP_20_BODY}, page_extra=b" /Annots [" + arr1 + b"] /Annots [" + arr2 + b"]"
    )
    pdf = pikepdf.open(io.BytesIO(data))
    try:
        annots = pdf.get_object((3, 0)).get("/Annots")
        # QPDF warns "last occurrence overrides earlier ones" and reads the second array
        # (its entries name both /N and /R), while the first raw /Annots names only /N.
        assert isinstance(annots, pikepdf.Array) and len(annots) == 2
        ap0 = annots[0].get("/AP")
        assert ap0.get("/N") is not None and ap0.get("/R") is not None
        # Construction wrote two /Annots keys: raw byte spans cannot be bound to the
        # resolved list unambiguously, and must never be taken from the first by length.
        spans = qpdf_backend._raw_annots_element_spans(pdf, data, annots, (3, 0))
    finally:
        pdf.close()
    assert spans is None, spans


def test_r6_finding2_shared_indirect_ap_limit_checked_without_product_and_flat_memory(
    monkeypatch,
):
    row_calls = []
    real_rows = qpdf_backend._planned_stream_rows

    def row_spy(*args, **kwargs):
        row_calls.append(1)
        return real_rows(*args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_planned_stream_rows", row_spy)
    peaks = {}
    for n in (50, 100, 200):
        # Construction: n annotations share indirect /AP 6 0 R whose direct /N states
        # dict names n states, all naming stream 20 0 R -> n*n items by construction.
        # With max_items_per_page=n that must raise LimitExceededError(allowed=n, found=n*n)
        # without building the row product or reading any stream.
        a = {100 + i: b"<< /Subtype /Text /AP 6 0 R >>" for i in range(n)}
        d = page_file(
            b" ".join(b"%d 0 R" % i for i in a),
            {
                **a,
                6: b"<< /N << " + b" ".join(b"/S%d 20 0 R" % i for i in range(n)) + b" >> >>",
                20: AP_20_BODY,
            },
        )
        with pdfacts.open(d, limits=pdfacts.Limits(max_items_per_page=n)) as doc:
            tracemalloc.start()
            try:
                with pytest.raises(pdfacts.LimitExceededError) as raised:
                    pdfacts.appearances(doc, 0, 10)
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        assert raised.value.allowed == n and raised.value.found == n * n
        peaks[n] = peak
    assert row_calls == []
    assert peaks[200] < 500_000, peaks
    assert max(peaks.values()) < 2_000_000, peaks


def test_r6_finding2_shared_indirect_ap_broken_child_not_spent_per_annotation(monkeypatch):
    calls = []
    real_names = qpdf_backend._names_in

    def spy(*args, **kwargs):
        calls.append(1)
        return real_names(*args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_names_in", spy)
    n = 40
    ann = {100 + i: b"<< /Subtype /Text /AP 6 0 R >>" for i in range(n)}
    states = b"<< /A 50 0 R /B 20 0 R /C 20 0 R >>"
    d = page_file(
        b" ".join(b"%d 0 R" % i for i in ann),
        {**ann, 6: b"<< /N " + states + b" >>", 50: b"]", 20: AP_20_BODY},
    )
    with pdfacts.open(d) as doc:
        found = pdfacts.appearances(doc, 0, 1000)
    # Construction: one shared /AP whose /N has 3 states (/A broken object 50 `]`,
    # /B and /C clean stream 20 0 R) listed in each of the 40 /Annots places.
    assert isinstance(found, tuple) and len(found) == 3 * n, found
    assert len(calls) == 1, len(calls)
    # Shared plan still shared (one _names_in call, 3*n items), each item failed row.
    _assert_all_failed_rows(found, 3 * n)
    for place in range(n):
        for it in found[3 * place : 3 * place + 3]:
            assert it.annotation.annotation_index == place


def test_r6_finding3_file_values_and_page_number_unknown_forwarded_and_documented(monkeypatch):
    from test_pages import object_stream_file

    doc = pdfacts.appearances.__doc__ or ""
    assert "unreadable where QPDF's values for the file are unknown" not in doc, doc
    assert "unchanged" in doc, doc

    # Construction: object 9 named twice in one object stream's header -> QPDF's file
    # values are unknown with reason invalid-in-file (the object-stream warning text).
    data = object_stream_file([(9, b"2"), (9, b"3")], {9: 0})
    with pdfacts.open(data) as document:
        found = pdfacts.appearances(document, 0, 100)
        ann = pdfacts.annotations(document, 0)
    assert isinstance(found, Unknown) and found.reason is UnknownReason.INVALID, found
    assert "object stream" in found.detail
    assert isinstance(ann, Unknown) and found == ann

    # Page object number unknown (engines disagree on MediaBox) forwarded unchanged:
    # its reason is engines-disagree, not unreadable.
    original = qpdf_backend.QpdfDocument.page_object

    def off_media_box(self, index):
        page = original(self, index)
        return type(page)(
            page.object_number,
            page.generation,
            (0.0, 0.0, 199.0, 200.0),
            None,
            None,
            None,
            False,
        )

    monkeypatch.setattr(qpdf_backend.QpdfDocument, "page_object", off_media_box)
    plain = page_file(b"<< /Subtype /Text >>", {})
    with pdfacts.open(plain) as document:
        found2 = pdfacts.appearances(document, 0, 100)
        ref_num = document.pages[0].ref.object_number
    assert isinstance(ref_num, Unknown) and ref_num.reason is UnknownReason.ENGINES_DISAGREE
    assert found2 == ref_num and found2.reason is UnknownReason.ENGINES_DISAGREE


def test_r6_finding1_page_in_objstm_direct_annots_is_content_keyed():
    bad = b"<< /Subtype /Text /AP << /D 50 0 R >> >>"
    good = b"<< /Subtype /Text >>"
    # Construction: page 3 itself sits in object stream 7 with a direct /Annots
    # array of 8 identical /D-failed entries and 1 no-/AP entry (verified to fail
    # on the pre-fix source as [8 items, whole-call spent Unknown]).
    for order in ([good] + [bad] * 8, [bad] * 8 + [good]):
        page = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Annots ["
            + b" ".join(order)
            + b"] >>"
        )
        data = build_with_object_stream(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                50: b"]",
            },
            [(3, page)],
            {3: 0},
            1,
        )
        with pdfacts.open(data) as doc:
            r1 = pdfacts.appearances(doc, 0, 1000)
            r2 = pdfacts.appearances(doc, 0, 1000)
        assert r1 == r2
        _assert_eight_failed_rows(r1, order, bad)


def test_r6_finding1_unavailable_spans_refuse_with_documented_unknown(monkeypatch):
    monkeypatch.setattr(qpdf_backend, "_raw_annots_element_spans", lambda *args, **kwargs: None)
    d = page_file(b"<< /Subtype /Text /AP << /N 20 0 R >> >>", {20: AP_20_BODY})
    with pdfacts.open(d) as doc:
        found = pdfacts.appearances(doc, 0, 1000)
    assert isinstance(found, Unknown) and found.reason is UnknownReason.UNREADABLE, found
    assert found.detail == qpdf_backend._AP_SPANS_UNBOUND, found.detail


# --- Review task 170 (#192 round 7): exact adjusted header, places warnings ----


def _r7_xyz_bodies():
    a = b"<< /Subtype /Text /AP << /N 20 0 R >> >>"
    arr = b"[" + a + b" " + a.replace(b"20", b"21") + b"]"
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Annots "
        + arr
        + b" >>"
    )
    obj = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        20: stream(b"A"),
        21: stream(b"B"),
    }
    x = build({**obj, 3: b" " * 48 + page}, 1)
    y = b" " * x.index(b"3 0 obj") + b"3 0 obj << /Annots [<<>> <<>>] >> endobj\n" + x
    z = x.replace(
        b"3 0 obj\n" + b" " * 48, b"3%3 0 obj << /Annots [<<>> <<>>] >>\n0 obj\n".ljust(56)
    )
    return obj, x, y, z


@pytest.mark.parametrize("which", ["x", "y", "z"])
def test_r7_finding12_xyz_plain_array_gives_constructed_A_and_B(which):
    _obj, x, y, z = _r7_xyz_bodies()
    data = {"x": x, "y": y, "z": z}[which]
    # Expected from construction: the real page 3 names two direct annotations,
    # first /N 20 0 R (stream b"A"), second /N 21 0 R (stream b"B"), both streams
    # without /BBox or /Matrix (so bbox and matrix are None).
    with pdfacts.open(data) as doc:
        w0 = list(doc.warnings)
        r1 = pdfacts.appearances(doc, 0, 10)
        r2 = pdfacts.appearances(doc, 0, 10)
        assert list(doc.warnings) == w0 == []
        assert not doc._qpdf.misread()
    assert r1 == r2 and isinstance(r1, tuple) and len(r1) == 2, r1
    first, second = r1
    assert (first.ref, first.data, first.kind) == (
        ObjectRef(object_number=20, generation=0),
        b"A",
        pdfacts.AppearanceKind.NORMAL,
    )
    assert (second.ref, second.data, second.kind) == (
        ObjectRef(object_number=21, generation=0),
        b"B",
        pdfacts.AppearanceKind.NORMAL,
    )
    assert first.annotation.annotation_index == 0 and second.annotation.annotation_index == 1
    assert (
        first.bbox is None
        and first.matrix is None
        and second.bbox is None
        and second.matrix is None
    )


def _r7_nd_files():
    a = b"<< /Subtype /Text /AP << /N 20 0 R >> >>"
    arr = b"[" + a + b" " + a.replace(b"20 0 R", b"21 0 R /D 21 0 R") + b"]"
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Annots "
        + arr
        + b" >>"
    )
    obj = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        20: stream(b"A"),
        21: stream(b"B"),
    }
    x = build({**obj, 3: b" " * 48 + page}, 1)
    y = b" " * x.index(b"3 0 obj") + b"3 0 obj << /Annots [<<>> <<>>] >> endobj\n" + x
    z = x.replace(
        b"3 0 obj\n" + b" " * 48, b"3%3 0 obj << /Annots [<<>> <<>>] >>\n0 obj\n".ljust(56)
    )
    return x, y, z


@pytest.mark.parametrize("which", ["x", "y", "z"])
def test_r7_finding12_nd_variant_limit2_raises_found3_for_x_y_z(which):
    x, y, z = _r7_nd_files()
    data = {"x": x, "y": y, "z": z}[which]
    # Expected from construction: entry 1 has /N -> 1 item; entry 2 has /N and /D
    # -> 2 items; total 3 items > max_items_per_page=2 -> LimitExceededError(found=3)
    # for all three files (reviewer: x raised found=3 while y and z returned two A rows).
    with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=2)) as doc:
        with pytest.raises(pdfacts.LimitExceededError) as exc:
            pdfacts.appearances(doc, 0, 10)
    assert (
        exc.value.limit == "max_items_per_page" and exc.value.allowed == 2 and exc.value.found == 3
    )

    # Without limit: 3 items in /Annots then N,R,D order, both naming stream 21 -> B.
    with pdfacts.open(data) as doc:
        r = pdfacts.appearances(doc, 0, 10)
    assert isinstance(r, tuple) and len(r) == 3, r
    assert [it.kind for it in r] == [
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.DOWN,
    ]
    assert [it.data for it in r] == [b"A", b"B", b"B"]
    assert [it.ref for it in r] == [
        ObjectRef(object_number=20, generation=0),
        ObjectRef(object_number=21, generation=0),
        ObjectRef(object_number=21, generation=0),
    ]


def test_r7_finding1_indirect_annots_array_with_prefix_and_500_space_prefix():
    a = b"<< /Subtype /Text /AP << /N 20 0 R >> >>"
    arr = b"[" + a + b" " + a.replace(b"20", b"21") + b"]"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            b" /Annots 10 0 R >>"
        ),
        10: arr,
        20: stream(b"A"),
        21: stream(b"B"),
    }
    base = build(objects, 1)
    for pad in (b"junk prefix\n", b" " * 500):
        data = pad + base
        with pdfacts.open(data) as doc:
            r = pdfacts.appearances(doc, 0, 10)
        assert isinstance(r, tuple) and len(r) == 2, (len(pad), r)
        assert [it.data for it in r] == [b"A", b"B"], (len(pad), r)


def test_r7_finding12_raw_obj_body_start_exact_offset_comments_and_never_search_ahead():
    # Unit checks from construction of exact location and comment separators:
    objgen = (3, 0)
    body1 = b"<< /Subtype /Text >>"
    d_ok = b"3 0 obj\n" + body1 + b"\nendobj\n"
    off = d_ok.index(b"3 0 obj")
    got = qpdf_backend._raw_obj_body_start(d_ok, off, objgen)
    assert got is not None and d_ok[got : got + len(body1)] == body1

    # Comments and whitespace as separators between number, generation, obj and body.
    d_comment = b"3% note: 9 9 obj << fake >>\n0%gen comment\nobj%body comment\n" + body1
    got_c = qpdf_backend._raw_obj_body_start(d_comment, 0, objgen)
    assert got_c is not None and d_comment[got_c : got_c + len(body1)] == body1

    # Never search ahead: real header 20 bytes after the xref offset must give None,
    # not match the header ahead.
    d_ahead = b" " * 20 + b"3 0 obj\n" + body1
    assert qpdf_backend._raw_obj_body_start(d_ahead, 0, objgen) is None

    # Wrong generation or wrong object number at that exact spot gives None.
    assert qpdf_backend._raw_obj_body_start(b"3 1 obj\n" + body1, 0, (3, 0)) is None
    assert qpdf_backend._raw_obj_body_start(b"4 0 obj\n" + body1, 0, (3, 0)) is None
    # Missing separator between number and generation is not an exact header.
    assert qpdf_backend._raw_obj_body_start(b"30obj " + body1, 0, (3, 0)) is None


def _r7_mixed_pdfs():
    obj = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        20: stream(b"A"),
        21: stream(b"B"),
        5: b"<< /Type /Annot /Type /Annot /Subtype /Text /AP << /N 20 0 R >> >>",
    }
    mixed = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
        b" /Annots [5 0 R << /Subtype /Text >>] >>"
    )
    page_ind = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Annots 10 0 R >>"
    )
    arr = b"[5 0 R << /Subtype /Text >>]"
    return {
        "page_uncompressed": build({**obj, 3: mixed}, 1),
        "page_in_objstm": build_with_object_stream(dict(obj), [(3, mixed)], {3: 0}, 1),
        "indirect_annots_in_objstm_plain": build_with_object_stream(
            {**obj, 3: page_ind}, [(10, arr)], {10: 0}, 1
        ),
        "indirect_annots_in_objstm_flate": _flate_objstm_file({**obj, 3: page_ind}, {10: arr}),
    }


def _flate_objstm_file(uncompressed: dict[int, bytes], compressed: dict[int, bytes]) -> bytes:
    # Byte-level file with cross-reference stream and one Flate-compressed ObjStm
    # (object 7) holding `compressed` as {objnum: raw body}.
    import struct

    nums = sorted(compressed)
    offs: list[int] = []
    body = b""
    for num in nums:
        offs.append(len(body))
        body += compressed[num] + b" "
    head = b" ".join(b"%d %d" % (num, off) for num, off in zip(nums, offs, strict=True)) + b" "
    payload = head + body
    comp = zlib.compress(payload)
    first = len(head)
    n = len(nums)

    raw = bytearray(b"%PDF-1.7\n")
    offsets: dict[int, int] = {}
    for num in sorted(uncompressed):
        offsets[num] = len(raw)
        raw += b"%d 0 obj\n%s\nendobj\n" % (num, uncompressed[num])
    offsets[7] = len(raw)
    raw += (
        b"7 0 obj\n<< /Type /ObjStm /N %d /First %d /Length %d /Filter /FlateDecode >>\nstream\n"
        % (n, first, len(comp))
        + comp
        + b"\nendstream\nendobj\n"
    )
    xref_pos = len(raw)
    max_n = max([*offsets, *nums]) + 1
    rows = bytearray(struct.pack(">BIH", 1, 0, 65535))
    for num in range(1, max_n):
        if num in offsets:
            rows += struct.pack(">BIH", 1, offsets[num], 0)
        elif num in nums:
            rows += struct.pack(">BIH", 2, 7, nums.index(num))
        else:
            rows += struct.pack(">BIH", 0, 0, 0)
    raw += (
        b"8 0 obj\n<< /Type /XRef /Size %d /Root 1 0 R /W [1 4 2] /Length %d >>\nstream\n"
        % (max_n, len(rows))
        + bytes(rows)
        + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % xref_pos
    )
    return bytes(raw)


@pytest.mark.parametrize(
    "variant",
    [
        "page_uncompressed",
        "page_in_objstm",
        "indirect_annots_in_objstm_plain",
        "indirect_annots_in_objstm_flate",
    ],
)
def test_r7_finding3_mixed_dup_type_entry_fails_with_failed_row_all_objstm_placements(variant):
    # Expected from construction: entry 0 is object 5 whose /Type key is duplicated
    # (QPDF warns on it and drops/flags entry); entry 1 is a direct annotation with
    # no /AP (gives no rows). Per rule for a warned entry whose subtype name was read
    # (as test_review4_item1 and uncompressed control): exactly ONE failed row with
    # kind None, state None, ref/bbox/matrix None and data Unknown unreadable.
    data = _r7_mixed_pdfs()[variant]
    with pdfacts.open(data) as doc:
        w0 = list(doc.warnings)
        r1 = pdfacts.appearances(doc, 0, 10)
        r2 = pdfacts.appearances(doc, 0, 10)
        assert list(doc.warnings) == w0
    for r in (r1, r2):
        assert isinstance(r, tuple) and len(r) == 1, (variant, r)
        row = r[0]
        assert row.kind is None and row.state is None
        assert row.ref is None and row.bbox is None and row.matrix is None
        assert isinstance(row.data, Unknown) and row.data.reason is UnknownReason.UNREADABLE, (
            row.data
        )
        assert row.data.detail == "QPDF warns while an appearance stream is read", row.data
        assert row.annotation.annotation_index == 0 and row.annotation.object_number == 5


# --- Review task 177 (#192 round 8): header origin, planning warning scope -----


def _r8_header_files():
    a = b"<< /Subtype /Text /AP << /N 20 0 R >> >>"
    arr = b"[" + a + b" " + a.replace(b"20 0 R", b"21 0 R /D 21 0 R") + b"]"
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Annots "
        + arr
        + b" >>"
    )
    obj = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        20: stream(b"A"),
        21: stream(b"B"),
    }
    x = build({**obj, 3: b" " * 48 + page}, 1)
    u = re.sub(rb"(?m)^([0-9]{10}) 00000 n ", lambda m: b"%010d 00000 n " % (int(m[1]) + 1024), x)
    u = re.sub(rb"startxref\n([0-9]+)", lambda m: b"startxref\n%d" % (int(m[1]) + 1024), u)
    d1024 = (
        b" " * 1024
        + u.split(b"startxref")[0].ljust(1024)
        + u.replace(arr, (b"[" + a + b" " + a + b"]").ljust(len(arr)))
    )
    d1023_v17 = b" " * 1023 + b"%PDF-001.7\n" + x[11:]
    d1023_plain = b" " * 1023 + b"%PDF-1.7\n" + x[len(b"%PDF-1.7\n") :]
    return d1024, d1023_v17, d1023_plain


@pytest.mark.parametrize("lim", [None, 2], ids=["no-limit", "limit-2"])
def test_r8_finding1_header_at_1024_qpdf_cannot_find_gives_unbound_refusal(lim):
    from pdfacts.backends.qpdf import _AP_SPANS_UNBOUND

    d1024, _v17, _plain = _r8_header_files()
    # Expected: QPDF missed the header at 1024 (warns can't find PDF header), so the raw
    # array origin is unaccounted -> documented unbound refusal for both limits.
    limits = None if lim is None else pdfacts.Limits(max_items_per_page=lim)
    with pdfacts.open(d1024, limits=limits) as doc:
        found = pdfacts.appearances(doc, 0, 10)
    assert isinstance(found, Unknown) and found.reason is UnknownReason.UNREADABLE, found
    assert found.detail == _AP_SPANS_UNBOUND, found
    # Unit check on origin rule after public behaviour: start 1024 refused, QPDF warning refused.
    assert qpdf_backend._pdf_header_offset(d1024, ["stream <input>: can't find PDF header"]) is None
    assert qpdf_backend._pdf_header_offset(d1024, []) is None


@pytest.mark.parametrize("which", ["1023-version-001.7", "1023-version-1.7"])
def test_r8_finding1_header_at_1023_with_long_version_accepted_gives_A_B_B(which):
    d1024, d1023_v17, d1023_plain = _r8_header_files()
    data = d1023_v17 if which == "1023-version-001.7" else d1023_plain
    # Expected from construction and QPDF's own acceptance (start 1023 <= 1023, no
    # "can't find PDF header" warning): real page 3's /Annots has two direct entries:
    # first /N 20 0 R (b"A"), second /N 21 0 R /D 21 0 R (b"B" under N and under D).
    with pdfacts.open(data) as doc:
        r1 = pdfacts.appearances(doc, 0, 10)
        r2 = pdfacts.appearances(doc, 0, 10)
    assert r1 == r2 and isinstance(r1, tuple) and len(r1) == 3, r1
    a, b1, b2 = r1
    assert (a.kind, a.ref, a.data) == (
        pdfacts.AppearanceKind.NORMAL,
        ObjectRef(object_number=20, generation=0),
        b"A",
    )
    assert (b1.kind, b1.ref, b1.data) == (
        pdfacts.AppearanceKind.NORMAL,
        ObjectRef(object_number=21, generation=0),
        b"B",
    )
    assert (b2.kind, b2.ref, b2.data) == (
        pdfacts.AppearanceKind.DOWN,
        ObjectRef(object_number=21, generation=0),
        b"B",
    )
    assert [s.annotation.annotation_index for s in r1] == [0, 1, 1]
    assert qpdf_backend._pdf_header_offset(data, []) == 1023


@pytest.mark.parametrize("pair_idx", [0, 1], ids=["pair1-Subtype", "pair2-indirect-AP"])
@pytest.mark.parametrize("group", [(3, 5), (10, 5), (5,)], ids=["g3-5", "g10-5", "g5"])
def test_r8_planning_warning_any_object_gives_failed_row_for_groups(pair_idx, group):
    # Reviewer task-177 verbatim pair/group construction.
    a = b"<< /Subtype /Text /AP << /N 20 0 R >> >>"
    arr = b"[" + a + b" " + a.replace(b"20 0 R", b"21 0 R /D 21 0 R") + b"]"
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Annots "
        + arr
        + b" >>"
    )
    obj = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        20: stream(b"A"),
        21: stream(b"B"),
    }
    pairs = [
        (b"<< /K /X#Z /Subtype /Text /AP << /N 20 0 R >> >>", b"[5 0 R << /Subtype /Text >>]"),
        (b"<< /K /X#Z /N 20 0 R >>", b"[<< /Subtype /Text /AP 5 0 R >>]"),
    ]
    bad, mix = pairs[pair_idx]
    o = {**obj, 3: page.replace(arr, b"10 0 R" if 10 in group else mix), 5: bad, 10: mix}
    slots = [(i, o.pop(i)) for i in group]
    b = build_with_object_stream(o, slots, {n: i for i, n in enumerate(group)}, 1)

    # Expected from construction and Lead's decision (same rule as #243): a warning QPDF
    # gives during planning of this page's appearances leaves EVERY appearance item with
    # the documented failed row (kind, state, ref, bbox, matrix all None; data Unknown
    # unreadable with _AP_WARNED). Group (5,) on pre-fix already gave this exact row, and
    # its annotation ref is identical in all three groups of the same pair.
    want_data = Unknown(UNREADABLE, qpdf_backend._AP_WARNED)
    with pdfacts.open(b) as doc:
        r1 = pdfacts.appearances(doc, 0, 10)
        r2 = pdfacts.appearances(doc, 0, 10)
    assert r1 == r2 and isinstance(r1, tuple) and len(r1) >= 1, (pair_idx, group, r1)
    assert r1[0].data == want_data, (pair_idx, group, r1[0].data)
    assert [row.annotation.annotation_index for row in r1] == list(range(len(r1)))
    for row in r1:
        assert row.kind is None and row.state is None, row
        assert row.ref is None and row.bbox is None and row.matrix is None, row
        assert row.data == want_data, row.data
        assert isinstance(row.annotation, pdfacts.AnnotationRef) and row.annotation.kind == "Text"


# --- Review task 185 (#192 round 9): memory, page-level rule, origin cache -----


def test_r9_planning_warning_peak_memory_roughly_linear():
    # Verbatim reviewer construction (task 185, point 1): n indirect annotations
    # share one /AP object 6 whose /N states dictionary holds one broken /A 50 0 R
    # and n-1 stream entries /S0../S(n-2) naming stream 20. With limit n, the
    # shared intermediate plan counts n holders * n states = n*n items, so
    # check_items must raise LimitExceededError(found=n*n) without building
    # per-holder n-tuples of failed segments (memory must not grow as n^2).
    peaks = {}
    for n in (50, 100, 200):
        a = {100 + i: b"<< /Subtype /Text /AP 6 0 R >>" for i in range(n)}
        data = page_file(
            b" ".join(b"%d 0 R" % i for i in a),
            {
                **a,
                6: b"<< /N << /A 50 0 R "
                + b" ".join(b"/S%d 20 0 R" % i for i in range(n - 1))
                + b" >> >>",
                50: b"]",
                20: AP_20_BODY,
            },
        )
        assert not tracemalloc.is_tracing()
        with pdfacts.open(data, limits=pdfacts.Limits(max_items_per_page=n)) as doc:
            tracemalloc.start()
            try:
                found = pdfacts.appearances(doc, 0, 10)
                raise AssertionError(f"expected LimitExceededError, got {type(found)}")
            except pdfacts.LimitExceededError as exc:
                assert exc.limit == "max_items_per_page" and exc.allowed == n
                assert exc.found == n * n, (n, exc.found)
                _cur, peak = tracemalloc.get_traced_memory()
                peaks[n] = peak
            finally:
                tracemalloc.stop()
        assert not tracemalloc.is_tracing()
    # Roughly linear, not quadratic (pre-fix reviewer peaks ~433k / ~1.42M / ~5.66M).
    assert peaks[200] <= 6 * peaks[50] + 300_000, peaks
    assert peaks[200] < 1_000_000, peaks


def test_r9_planning_warning_emits_failed_rows_after_check_items():
    # Construction: same shape with n=6 holders and 6 states (/A broken, 5 clean
    # streams) and no limit: every one of the 6*6 = 36 planned items is emitted
    # as a failed row in place order (6 per place, annotation_index 0..5 each 6 times).
    n = 6
    a = {100 + i: b"<< /Subtype /Text /AP 6 0 R >>" for i in range(n)}
    data = page_file(
        b" ".join(b"%d 0 R" % i for i in a),
        {
            **a,
            6: b"<< /N << /A 50 0 R "
            + b" ".join(b"/S%d 20 0 R" % i for i in range(n - 1))
            + b" >> >>",
            50: b"]",
            20: AP_20_BODY,
        },
    )
    found = appearances_of(data)
    _assert_all_failed_rows(found, n * n)
    assert [r.annotation.annotation_index for r in found] == [i for i in range(n) for _ in range(n)]
    assert all(
        r.annotation.kind == "Text" and r.annotation.object_number == 100 + (i // n)
        for i, r in enumerate(found)
    ), found


def test_r9_compressed_page_rejected_header_origin_still_known_A(monkeypatch):
    # Verbatim reviewer construction (task 185, point 3): page 3 inside an object
    # stream has a direct /Annots array with one /N 20 0 R appearance; header is
    # pushed to byte 1024 so QPDF warns it cannot find the header and the header
    # origin is rejected. Compressed objects take spans from the decoded object
    # stream (no file offsets), so this one item stays known: stream 20 holds b"A".
    import synthetic.builder as builder_mod

    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
        b" /Annots [<< /Subtype /Text /AP << /N 20 0 R >> >>] >>"
    )
    monkeypatch.setattr(builder_mod, "HEADER", b" " * 1024 + builder_mod.HEADER)
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            20: stream(b"A"),
        },
        [(3, page)],
        {3: 0},
        1,
    )
    data = data.split(b"startxref")[0].ljust(2048) + data[1024:]
    with pdfacts.open(data) as doc:
        assert any("can't find PDF header" in w for w in doc.warnings), doc.warnings
        r = pdfacts.appearances(doc, 0, 10)
        r2 = pdfacts.appearances(doc, 0, 10)
    assert r == r2
    assert isinstance(r, tuple) and len(r) == 1, r
    row = r[0]
    assert row.kind is pdfacts.AppearanceKind.NORMAL and row.state is None, row
    assert row.ref == ObjectRef(object_number=20, generation=0), row.ref
    assert row.bbox is None and row.matrix is None and row.data == b"A", row
    assert row.annotation.kind == "Text" and row.annotation.annotation_index == 0, row.annotation
    assert row.annotation.object_number is None and row.annotation.generation is None, (
        row.annotation
    )


def test_r9_annot_header_origin_interrupt_before_ready_next_read_still_A_B_B():
    # Reviewer settrace construction (task 185, point 4): raise KeyboardInterrupt
    # at the line `self._hdr_origin = origin` — on unfixed code `ready` is already
    # True while `origin` has not been stored, so the cache stays stuck at None.
    # With `origin` stored before `ready`, an interrupt there leaves `ready` False
    # and the next read recomputes and gives A, B, B.
    import inspect

    lines, start_ln = inspect.getsourcelines(qpdf_backend.QpdfDocument._annot_header_origin)
    matches = [
        start_ln + i for i, line in enumerate(lines) if line.strip() == "self._hdr_origin = origin"
    ]
    assert len(matches) == 1, matches
    target_line = matches[0]
    data = _r8_header_files()[-1]  # d1023_plain: clean A, B, B after origin cache succeeds

    def hook(frame, event, arg):
        if (
            frame.f_code.co_name == "_annot_header_origin"
            and event == "line"
            and frame.f_lineno == target_line
        ):
            raise KeyboardInterrupt
        return hook

    interrupted = False
    with pdfacts.open(data) as doc:
        sys.settrace(hook)
        try:
            pdfacts.appearances(doc, 0, 10)
        except KeyboardInterrupt:
            interrupted = True
        finally:
            sys.settrace(None)
        assert interrupted, "hook never interrupted _annot_header_origin"
        r1 = pdfacts.appearances(doc, 0, 10)
        r2 = pdfacts.appearances(doc, 0, 10)

    assert isinstance(r1, tuple) and len(r1) == 3, r1
    assert r1 == r2, (r1, r2)
    assert [row.data for row in r1] == [b"A", b"B", b"B"], r1
    assert [row.ref for row in r1] == [
        ObjectRef(object_number=20, generation=0),
        ObjectRef(object_number=21, generation=0),
        ObjectRef(object_number=21, generation=0),
    ], r1
    assert [row.kind for row in r1] == [
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.NORMAL,
        pdfacts.AppearanceKind.DOWN,
    ], r1
