"""Synthetic documents with explicit trailer entries and string bytes."""

from datetime import UTC, datetime, timedelta

import pytest

import pdfacts as p
from synthetic.builder import build


def file_with_info(entries=b"", ref=b"4 0 R"):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 200] >>",
            4: b"<< " + entries + b" >>",
        },
        1,
    )
    if ref is None:
        return data
    return data.replace(b"/Root 1 0 R", b"/Root 1 0 R /Info " + ref)


def read(*args):
    with p.open(file_with_info(*args)) as document:
        return p.document_info(document)


def string(raw):
    return b"<" + raw.hex().encode() + b">"


@pytest.mark.parametrize("wide", [False, True])
def test_standard_fields(wide):
    keys = ("Title", "Author", "Subject", "Keywords", "Creator", "Producer")

    def encode(text):
        return b"\xfe\xff" + text.encode("utf-16-be") if wide else text.encode("latin-1")

    entries = [b"/" + key.encode() + b" " + string(encode(key + "é")) for key in keys]
    date = encode("D:20270102091500+01'00'")
    entries.extend(
        [b"/CreationDate " + string(date), b"/ModDate " + string(encode("20270102081500Z"))]
    )
    info = read(b" ".join(entries))
    for key in keys:
        value = getattr(info, key.lower())
        assert value.written == encode(key + "é")
        assert value.text == key + "é"
    d = info.creation_date
    assert d.written == date
    assert (d.year, d.month, d.day, d.hour, d.minute, d.second) == (2027, 1, 2, 9, 15, 0)
    assert d.utc_offset == timedelta(hours=1)
    assert info.modification_date.utc_offset == timedelta(0)
    assert (
        d.instant() == info.modification_date.instant() == datetime(2027, 1, 2, 8, 15, tzinfo=UTC)
    )


def test_partial_date():
    d = read(b"/CreationDate (D:2027)").creation_date
    assert d.year == 2027
    assert (d.month, d.day, d.hour, d.minute, d.second, d.utc_offset) == (None,) * 6
    assert isinstance(d.instant(), p.Unknown)


@pytest.mark.parametrize("raw", [b"D:20271302", b"D:20270230", b"27", b"D:20270102091500+2400"])
def test_bad_dates_keep_bytes(raw):
    d = read(b"/ModDate " + string(raw)).modification_date
    assert d.reason is p.UnknownReason.INVALID
    assert d.written == raw


@pytest.mark.parametrize("raw", [b"\xfe\xff\x00", b"\xfe\xff\xd8\x00"])
def test_bad_utf16(raw):
    value = read(b"/Title " + string(raw)).title
    assert value.written == raw
    assert value.text.reason is p.UnknownReason.INVALID


def test_shape():
    assert read(b"", None) is None
    assert read(b"", b"9").reason is p.UnknownReason.INVALID
    assert read().title is None


@pytest.mark.parametrize("name", [b"True", b"False", b"Unknown"])
def test_trapped_and_other(name):
    info = read(b"/Z 9 /Trapped /" + name + b" /A (abc)")
    assert info.trapped.raw == name
    (a, text), (z, number) = info.other
    assert (a.raw, text.written, text.text, z.raw) == (b"A", b"abc", "abc", b"Z")
    assert number.reason is p.UnknownReason.NOT_READ
    assert read(b"/Trapped (True)").trapped.reason is p.UnknownReason.INVALID


def test_disagreement_is_local(monkeypatch):
    from pdfacts.backends.pdfium import PdfiumDocument

    original = PdfiumDocument.meta_text

    def changed(self, key):
        return "other" if key == "Title" else original(self, key)

    monkeypatch.setattr(PdfiumDocument, "meta_text", changed)
    info = read(b"/Title (a) /Author (b)")
    assert info.title.reason is p.UnknownReason.ENGINES_DISAGREE
    assert info.author.text == "b"


@pytest.mark.parametrize(
    "hex_bytes",
    [
        "FEFF0041001B00",
        "FEFF0041001BD800001B0042",
        "EFBBBF411BFF1B42",
        "FFFE41001B0000D81B004200",
        "FEFF0041001BFFFD001B0042",
    ],
)
def test_validate_even_inside_a_language_escape(hex_bytes):
    raw = bytes.fromhex(hex_bytes)
    info = read(b"/Title " + string(raw) + b" /Extra " + string(raw) + b" /Author (kept)")
    assert info.author.text == "kept"
    for value in (info.title, info.other[0][1]):
        assert value.written == raw
        assert value.text.reason is p.UnknownReason.INVALID


def test_valid_language_escape():
    raw = bytes.fromhex("FEFF0041001B0065006E001B0042")
    assert read(b"/Title " + string(raw)).title == p.TextValue(raw, "AB")


def test_hidden_byte_in_date():
    raw = bytes.fromhex("FEFF0044003A0032003000320037005A001B00")
    value = read(b"/CreationDate " + string(raw)).creation_date
    assert value.written == raw
    assert value.reason is p.UnknownReason.INVALID


def test_unknown_dates_compare_by_reason_and_detail_only():
    info = read(b"/CreationDate (27) /ModDate (28)")
    a, b = info.creation_date, info.modification_date
    plain = p.Unknown(a.reason, a.detail)
    assert a.written == b"27" and b.written == b"28"
    assert a == b and a == plain and plain == a
    assert len({plain, a, b}) == 1
    assert {a: 1}[plain] == {plain: 1}[b] == 1
    assert a != p.Unknown(p.UnknownReason.UNREADABLE, a.detail)
    assert a != p.Unknown(a.reason, "different detail")
