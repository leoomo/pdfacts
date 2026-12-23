"""Appearance streams of /AP under a byte bound (issue #192).

Files come from the byte-level builder (and the synthetic byte-level
encryptor for encrypted files); expected values come from the construction
(AGENTS.md, rule 2). No script or appearance content is executed by the tests.
"""

from __future__ import annotations

import dataclasses
import io
import json
import subprocess
import sys
import time
import zlib
from pathlib import Path

import pikepdf
import pytest

import pdfacts
from pdfacts import Matrix, ObjectRef, Rect, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.qpdf import _AP_WARNED, _BEYOND_BOUND, _STREAM_ELSEWHERE
from pdfacts.core.strings import decode_name
from synthetic.builder import build, stream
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


def one_widget_file(ap_entry: bytes, objects: dict[int, bytes] | None = None) -> bytes:
    widget = (
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (w) /Rect [10 10 50 30] /F 4 "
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
        decode_name(b"Off"),
        decode_name(b"a"),
        decode_name(b"b"),
        decode_name(b"Off"),
        decode_name(b"On"),
    ]
    assert states[:5] == expected_names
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
    data = one_widget_file(
        b"/AP << /N << /Off 20 0 R /On 21 0 R >> >>",
        {20: drawn_off, 21: empty_on},
    )
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 2
    off_row, on_row = found
    assert off_row.state == decode_name(b"Off") and off_row.data == b"0 0 m 8 8 l S"
    assert on_row.state == decode_name(b"On") and on_row.data == b""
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
        assert row.data is not None or isinstance(row.data, Unknown)
        if reason is INVALID:
            assert isinstance(row.data, Unknown) and row.data.reason is INVALID
            assert row.ref is None and row.bbox is None and row.matrix is None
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
    assert all(s.state == decode_name(b"Yes") for s in found)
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


def test_where_annotations_is_unknown_appearances_is_the_same_unknown():
    # /Annots not an array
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

    # QPDF mis-read an object -> annotations() is Unknown unreadable
    d2 = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            b" /Annots [5 0 R] /Contents 4 0 R >>",
            4: stream(b"body"),
            5: (
                b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10]"
                b" /Contents 7 0 R /AP << /N 6 0 R >> >>"
            ),
            6: AP_20_BODY,
            7: b"18446744073709551617",
        },
        1,
    )
    with pdfacts.open(d2) as document:
        ann = pdfacts.annotations(document, 0)
        ap = pdfacts.appearances(document, 0, 100)
    assert isinstance(ann, Unknown) and ap == ann


def test_ten_broken_streams_unreadable_spent_detail_and_no_other_fact_lost():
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

            assert isinstance(ap, tuple) and len(ap) == 11
            # Clean first widget is unaffected and known.
            assert ap[0].data == b"clean normal bytes"
            # Ten broken streams: 8 unread with warning detail, 2 spent with spent detail.
            broken_rows = ap[1:]
            assert all(
                isinstance(s.data, Unknown) and s.data.reason is UNREADABLE for s in broken_rows
            )
            assert [s.data.detail for s in broken_rows] == (
                [_AP_WARNED] * 8 + [qpdf_backend._AP_SPENT] * 2
            )
            assert all(s.kind is pdfacts.AppearanceKind.ROLLOVER for s in broken_rows)
            # widgets() and annotations() keep their own quiet budget and match fresh.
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
    with pikepdf.open(io.BytesIO(enc), password="u") as pdf:
        page = pdf.pages[0]
        w1 = page.get("/Annots")[0]
        n_ref = w1.get("/AP").get("/N").objgen
        d_ref = w1.get("/AP").get("/D").objgen

    found = appearances_of(enc, 1000, password="u")
    assert not isinstance(found, Unknown) and len(found) == 3
    assert [s.kind.value for s in found] == ["N", "D", "N"]
    assert [s.data for s in found] == [plain_n, plain_d, plain_n]
    assert found[0].data is found[2].data
    assert found[0].ref == ObjectRef(object_number=n_ref[0], generation=n_ref[1])
    assert found[1].ref == ObjectRef(object_number=d_ref[0], generation=d_ref[1])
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
    found = pdfacts.appearances(document, 0, BOUND)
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
}))
"""


def test_large_inflating_appearance_streams_under_shared_bound_use_bounded_memory():
    comp = zlib.compress(bytes(32 << 20), 1)
    body = b"<< /Length %d /Filter /FlateDecode /BBox [0 0 10 10] >>\nstream\n%s\nendstream" % (
        len(comp),
        comp,
    )
    states = " ".join(f"/S{i} {20 + i} 0 R" for i in range(8)).encode()
    objects = {20 + i: body for i in range(8)}
    data = one_widget_file(b"/AP << /N << " + states + b" >> >>", objects)
    scratch = Path(__file__).resolve().parent.parent / "bench" / "out"
    scratch.mkdir(parents=True, exist_ok=True)
    pdf_path = scratch / "appearance-bomb-192.pdf"
    pdf_path.write_bytes(data)

    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-c", MEMORY_CHILD, str(pdf_path), str(1_200_000_000), "1000"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    wall = time.monotonic() - t0
    assert proc.returncode == 0, (proc.returncode, proc.stderr[-2000:])
    summary = json.loads(proc.stdout.strip().splitlines()[-1])
    assert summary["count"] == 8 and summary["reasons"] == ["not-read"], summary
    assert summary["peak_mb"] < 128.0 and summary["grown_mb"] < 32.0, summary
    assert wall < 2.0, wall


def test_non_utf8_state_name_listed_and_read():
    ap = b"/AP << /N << /#FF#FE 20 0 R /Off 21 0 R >> >>"
    data = one_widget_file(ap, {20: stream(b"non-utf8 state"), 21: stream(b"off stream")})
    found = appearances_of(data)
    assert not isinstance(found, Unknown) and len(found) == 2
    assert [s.state.raw for s in found if s.state is not None] == [b"Off", b"\xff\xfe"]
    assert [s.data for s in found] == [b"off stream", b"non-utf8 state"]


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
        assert all(isinstance(s.ref, ObjectRef) for s in found)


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
    # Indirect /AP with duplicate /N not shared: widget 10 uses 21, widget 11 clean /AP 22.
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
    assert found1[0].kind is None and found1[0].data == Unknown(UNREADABLE, _AP_WARNED)
    assert found1[1].data == b"stream six"

    # Shared indirect /AP 20 with duplicate /N: both annotations get the same unreadable
    # /AP item, and /AP is planned once.
    objects[20] = b"<< /N 5 0 R /N 6 0 R >>"
    calls = []
    real_plan_ap = qpdf_backend._ApPlanner.plan_ap

    def spy(self_obj, *args, **kwargs):
        calls.append(1)
        return real_plan_ap(self_obj, *args, **kwargs)

    monkeypatch.setattr(qpdf_backend._ApPlanner, "plan_ap", spy)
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
    assert len(calls) == 1

    # Inline duplicate /N directly in the annotation: QPDF warns on main view when
    # annotations_other resolves the /Annots items, so annotations() is Unknown as a
    # whole and appearances() is that same Unknown.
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
        ann = pdfacts.annotations(document, 0)
        ap = pdfacts.appearances(document, 0, 100)
    assert isinstance(ann, Unknown) and ap == ann


def test_states_dict_warning_kind_unreadable_shared_and_not(monkeypatch):
    objects = {
        40: b"<< /Yes 21 0 R /Yes 22 0 R >>",
        21: stream(b"yes21"),
        22: stream(b"yes22"),
        23: stream(b"r clean"),
    }
    ap1 = b"/AP << /N 40 0 R /R 23 0 R >>"
    # Not shared: one widget with bad N states dict and clean R.
    data1 = one_widget_file(ap1, objects)
    found1 = appearances_of(data1)
    assert not isinstance(found1, Unknown) and len(found1) == 2
    assert found1[0].kind is pdfacts.AppearanceKind.NORMAL and found1[0].state is None
    assert found1[0].data == Unknown(UNREADABLE, _AP_WARNED)
    assert found1[1].data == b"r clean"

    # Shared indirect states dict 40 under two different /AP dicts: planned once.
    from pdfacts.backends import qpdf as qpdf_backend

    calls = []
    real_plan_states = qpdf_backend._ApPlanner.plan_states

    def spy(self_obj, *args, **kwargs):
        calls.append(1)
        return real_plan_states(self_obj, *args, **kwargs)

    monkeypatch.setattr(qpdf_backend._ApPlanner, "plan_states", spy)
    data2 = page_file(
        b"10 0 R 11 0 R",
        {
            **objects,
            10: (
                b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10]"
                b" /AP << /N 40 0 R /R 23 0 R >> >>"
            ),
            11: (
                b"<< /Type /Annot /Subtype /Widget /Rect [20 0 30 10]"
                b" /AP << /N 40 0 R /R 23 0 R >> >>"
            ),
        },
    )
    found2 = appearances_of(data2)
    assert not isinstance(found2, Unknown) and len(found2) == 4
    assert found2[0].data == Unknown(UNREADABLE, _AP_WARNED)
    assert found2[2].data == Unknown(UNREADABLE, _AP_WARNED)
    assert found2[1].data == b"r clean" and found2[3].data == b"r clean"
    assert len(calls) == 1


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
    assert not isinstance(found, Unknown) and len(found) == 3
    assert found[0].kind is pdfacts.AppearanceKind.NORMAL
    assert isinstance(found[0].data, Unknown) and found[0].data.reason is UNREADABLE
    assert found[1].data == b"clean rollover"
    assert isinstance(found[2].data, Unknown) and found[2].data.reason is UNREADABLE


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
    real_subtype_entry = qpdf_backend._ApPlanner.subtype_entry

    def decode_spy(value):
        decode_calls.append(value)
        return real_decode(value)

    def subtype_spy(self_obj, value):
        subtype_calls.append(value)
        return real_subtype_entry(self_obj, value)

    monkeypatch.setattr(ap_module, "decode_name", decode_spy)
    monkeypatch.setattr(qpdf_backend._ApPlanner, "subtype_entry", subtype_spy)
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
