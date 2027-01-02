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
