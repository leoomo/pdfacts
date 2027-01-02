"""Information dictionary values and calendar dates."""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from pdfacts.core.document import Document
from pdfacts.core.strings import Name, _without_language_escapes, decode_name, decode_text_string
from pdfacts.core.values import Unknown, UnknownReason


@dataclass(frozen=True, slots=True)
class TextValue:
    """A PDF text string and its interpretation.

    - `written`: String bytes.
    - `text`: Decoded text or the reason decoding failed.
    """

    written: bytes
    text: str | Unknown


@dataclass(frozen=True, slots=True)
class PdfDate:
    """A date with the precision and offset the file gives.

    - `written`: Original string bytes.
    - `year`, `month`, `day`: Calendar fields, None for omitted parts.
    - `hour`, `minute`, `second`: Time fields, None for omitted parts.
    - `utc_offset`: Signed time east of UTC, None when unspecified.
    """

    written: bytes
    year: int
    month: int | None
    day: int | None
    hour: int | None
    minute: int | None
    second: int | None
    utc_offset: timedelta | None

    def instant(self) -> datetime | Unknown:
        """An aware datetime, using January, day one and zeros for omitted components."""
        if self.utc_offset is None:
            return Unknown(UnknownReason.UNREADABLE, "no UTC offset was written")
        return datetime(
            self.year,
            self.month or 1,
            self.day or 1,
            self.hour or 0,
            self.minute or 0,
            self.second or 0,
            tzinfo=timezone(self.utc_offset),
        )


@dataclass(frozen=True, slots=True)
class DocumentInfo:
    """The trailer's information dictionary.

    - `title`, `author`, `subject`, `keywords`: Descriptive strings.
    - `creator`, `producer`: Creating application and PDF producer.
    - `creation_date`, `modification_date`: Dates as written and parsed.
    - `trapped`: The /Trapped name.
    - `other`: Remaining entries in byte key order.
    """

    title: TextValue | None | Unknown
    author: TextValue | None | Unknown
    subject: TextValue | None | Unknown
    keywords: TextValue | None | Unknown
    creator: TextValue | None | Unknown
    producer: TextValue | None | Unknown
    creation_date: PdfDate | None | Unknown
    modification_date: PdfDate | None | Unknown
    trapped: Name | None | Unknown
    other: tuple[tuple[Name, TextValue | Unknown], ...]


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class _UnknownString(Unknown):
    written: bytes

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Unknown):
            return NotImplemented
        return (self.reason, self.detail) == (other.reason, other.detail)

    __hash__ = Unknown.__hash__


def invalid(raw, detail):
    return _UnknownString(UnknownReason.INVALID, detail, written=raw)


_DATE = re.compile(
    r"(?:D:)?([0-9]{4}(?:[0-9]{2}){0,5})(Z|([+-])([01][0-9]|2[0-3])'([0-5][0-9])'?)?"
)


def _date(raw, text):
    match = _DATE.fullmatch(text)
    if not match:
        return invalid(raw, "invalid PDF date syntax")
    digits, zone, sign, h, m = match.groups()
    year = int(digits[:4])
    fields = [int(digits[i : i + 2]) if i < len(digits) else None for i in range(4, 14, 2)]
    try:
        datetime(
            year,
            *(
                default if part is None else part
                for part, default in zip(fields, (1, 1, 0, 0, 0), strict=True)
            ),
        )
    except ValueError:
        return invalid(raw, "invalid PDF calendar date or time")
    offset = None
    if zone:
        offset = (
            timedelta()
            if zone == "Z"
            else timedelta(hours=int(h), minutes=int(m)) * (-1 if sign == "-" else 1)
        )
    return PdfDate(raw, year, *fields, offset)


def _text(raw: bytes) -> str | Unknown:
    # Validate the entire payload before discarding language escapes.
    for bom, encoding in (
        (codecs.BOM_UTF16_BE, "utf-16-be"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF8, "utf-8"),
    ):
        if raw.startswith(bom):
            try:
                text = raw[len(bom) :].decode(encoding)
            except UnicodeDecodeError:
                return Unknown(UnknownReason.INVALID, "invalid PDF text string")
            if "\ufffd" not in text:
                return _without_language_escapes(text)
            break
    else:
        text = decode_text_string(raw)
        if "\ufffd" not in text:
            return text
    return Unknown(UnknownReason.INVALID, "invalid PDF text string")


def _standard(entries, key, access):
    entry = entries.pop(key, None)
    if entry is None:
        return None
    kind, raw = entry
    if key == b"Trapped":
        if kind == "name" and raw in (b"True", b"False", b"Unknown"):
            return decode_name(raw)
        return Unknown(UnknownReason.INVALID, "invalid /Trapped name")
    if kind != "string":
        return Unknown(UnknownReason.INVALID, "expected a string in /Info")
    text = _text(raw)
    date = key in (b"CreationDate", b"ModDate")
    if isinstance(text, Unknown):
        return invalid(raw, text.detail) if date else TextValue(raw, text)
    other = access.meta_text(key.decode("ascii"))
    if other is not None and text != other:
        return _UnknownString(UnknownReason.ENGINES_DISAGREE, "different /Info text", written=raw)
    return _date(raw, text) if date else TextValue(raw, text)


def document_info(document: Document) -> DocumentInfo | None | Unknown:
    """Read the trailer's /Info dictionary, or None when absent."""
    if not isinstance(document, Document):
        raise TypeError("expected a pdfacts document")
    with document._access() as access:
        if access.qpdf_unknown is not None:
            return access.qpdf_unknown
        entries = access.info_entries()
        if access.lost_a_value():
            return Unknown(UnknownReason.UNREADABLE, "QPDF warns while reading /Info")
        if entries is None:
            return None
        if isinstance(entries, str):
            return Unknown(UnknownReason.INVALID, entries)
        keys = (
            b"Title Author Subject Keywords Creator Producer CreationDate ModDate Trapped".split()
        )
        values = [_standard(entries, key, access) for key in keys]
    other = []
    for key, (kind, raw) in sorted(entries.items()):
        value = (
            TextValue(raw, _text(raw))
            if kind == "string"
            else Unknown(UnknownReason.NOT_READ, "custom value is not a string")
        )
        other.append((decode_name(key), value))
    return DocumentInfo(*values, tuple(other))
