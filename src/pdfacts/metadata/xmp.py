"""Bounded reading and comparison of the catalog metadata packet."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from unicodedata import normalize
from xml.etree import ElementTree as ET

from pdfacts.core.document import Document
from pdfacts.core.refs import _is_int
from pdfacts.core.strings import Name
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.metadata.info import DocumentInfo, PdfDate, TextValue, invalid

_R = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
_D = "http://purl.org/dc/elements/1.1/"
_P = "http://ns.adobe.com/pdf/1.3/"
_X = "http://ns.adobe.com/xap/1.0/"
_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_BASE = "{http://www.w3.org/XML/1998/namespace}base"
# RDF syntax attributes unsupported on a document description. Compare
# whole IRIs so that extension properties sharing a stem remain unrelated.
_UNSUPPORTED = {
    _R + term
    for term in (
        "ID",
        "nodeID",
        "resource",
        "parseType",
        "datatype",
        "type",
        "RDF",
        "Description",
        "li",
        "aboutEach",
        "aboutEachPrefix",
        "bagID",
    )
}
_KEYS = {
    _D + "title": "title",
    _D + "creator": "creators",
    _D + "description": "description",
    _P + "Keywords": "keywords",
    _P + "Producer": "producer",
    _P + "Trapped": "trapped",
    _X + "CreatorTool": "creator_tool",
    _X + "CreateDate": "create_date",
    _X + "ModifyDate": "modify_date",
    _X + "MetadataDate": "metadata_date",
}


@dataclass(frozen=True, slots=True)
class XmpDate:
    """An ISO date retaining the precision of the property.

    - `written`: The property's text in UTF-8.
    - `year`, `month`, `day`: Calendar fields.
    - `hour`, `minute`, `second`, `fraction`: Time and fractional second digits.
    - `utc_offset`: None when absent.
    """

    written: bytes
    year: int
    month: int | None
    day: int | None
    hour: int | None
    minute: int | None
    second: int | None
    fraction: str | None
    utc_offset: timedelta | None


@dataclass(frozen=True, slots=True)
class XmpMetadata:
    """The packet and selected properties, None for absent properties.

    - `packet`: Decoded stream bytes.
    - `title`, `description`: The x-default texts.
    - `creators`: Creator names in sequence order.
    - `keywords`, `producer`, `trapped`: PDF namespace properties.
    - `creator_tool`: Creating application.
    - `create_date`, `modify_date`, `metadata_date`: XMP dates.
    """

    packet: bytes
    title: str | None | Unknown = None
    creators: tuple[str, ...] | None | Unknown = None
    description: str | None | Unknown = None
    keywords: str | None | Unknown = None
    producer: str | None | Unknown = None
    creator_tool: str | None | Unknown = None
    create_date: XmpDate | None | Unknown = None
    modify_date: XmpDate | None | Unknown = None
    metadata_date: XmpDate | None | Unknown = None
    trapped: str | None | Unknown = None


@dataclass(frozen=True, slots=True)
class MetadataComparison:
    """One pair of corresponding properties.

    - `field`: The DocumentInfo field name.
    - `info`, `xmp`: The original values.
    - `equal`: Whether equality is established, or why it is unknown.
    """

    field: str
    info: TextValue | PdfDate | Name | Unknown | None
    xmp: str | tuple[str, ...] | XmpDate | Unknown | None
    equal: bool | Unknown


_ISO = re.compile(
    r"(\d{4})(?:-(\d\d)(?:-(\d\d)(?:T(\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?(Z|[+-]\d\d:\d\d)?)?)?)?",
    re.ASCII,
)


def _date(text):
    raw = text.encode()
    match = _ISO.fullmatch(text)
    if not match:
        return invalid(raw, "invalid ISO date syntax")
    parts = [int(v) if v else None for v in match.groups()[:6]]
    try:
        datetime(
            *(v if v is not None else d for v, d in zip(parts, (1, 1, 1, 0, 0, 0), strict=True))
        )
    except ValueError:
        return invalid(raw, "invalid calendar date or time")
    zone = match[8]
    offset = None
    if zone == "Z":
        offset = timedelta()
    elif zone:
        h, m = int(zone[1:3]), int(zone[4:])
        if h > 23 or m > 59:
            return invalid(raw, "invalid time offset")
        offset = timedelta(hours=h, minutes=m) * (-1 if zone[0] == "-" else 1)
    return XmpDate(raw, *parts, match[7], offset)


def _bad(detail):
    return Unknown(UnknownReason.INVALID, detail)


class _Tree(ET.TreeBuilder):
    depth = 0

    def start(self, tag, attrs):
        self.depth += 1
        if self.depth > 64:
            raise ValueError("XMP depth exceeds 64")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _xml_text(packet: bytes) -> str:
    """Decode once and verify the declaration against the actual byte order."""
    if packet.startswith(b"\xfe\xff"):
        text = packet[2:].decode("utf-16-be")
        allowed = ("utf-16", "utf-16be")
    elif packet.startswith(b"\xff\xfe"):
        text = packet[2:].decode("utf-16-le")
        allowed = ("utf-16", "utf-16le")
    else:
        text = packet.decode("utf-8-sig")
        allowed = ("utf-8",)
    if text.startswith("\ufeff"):
        raise ValueError("duplicate XMP byte order mark")
    if text.startswith("<?xml"):
        declaration = text.partition("?>")[0]
        encoding = re.search(r"""\sencoding\s*=\s*["']([^"']*)["']""", declaration)
        if encoding and encoding[1].lower() not in allowed:
            raise ValueError("unsupported or conflicting XMP encoding declaration")
    return text


def _parse(packet):
    # The parser receives precisely the Unicode that passed preflight.
    text = _xml_text(packet)
    if "\x00" in text or re.search(
        r"(?i:<!\s*(?:DOCTYPE|ENTITY)|<\s*(?:[^<>\s:]+:)?include\b)"
        r"|<\?(?!(?:xml|xpacket|adobe-xap-filters)(?:[ \t\r\n]|\?>))",
        text,
    ):
        raise ValueError("forbidden declaration or external reference in XMP")
    parser = ET.XMLParser(target=_Tree())
    parser.feed(text)
    return parser.close()


def _scalar(text):
    if "\ufffd" in text:
        return _bad("replacement character in XMP text")
    return text


def _mixed(node) -> bool:
    """Only XML whitespace may surround an array or its items."""
    return bool((node.text or "").strip(" \t\n\r")) or any(
        (child.tail or "").strip(" \t\n\r") for child in node
    )


def _literal(text, language):
    if language:
        return _bad("unsupported language-qualified XMP literal")
    return _scalar(text)


def _iri(name: str) -> str:
    """RDF/XML names concatenate the namespace and local part without a separator."""
    if not name.startswith("{"):
        return name
    namespace, _, local = name[1:].partition("}")
    return namespace + local


def _element(node, key, inherited):
    # xml:lang applies down the tree. An explicit empty string resets it.
    language = node.get(_LANG, inherited)
    if node.attrib.keys() - {_LANG}:
        return _bad("unsupported RDF property attributes")
    if key not in ("title", "description", "creators"):
        if len(node):
            return _bad("expected a simple XMP property")
        return _literal(node.text or "", language)

    seq = key == "creators"
    if len(node) != 1 or _iri(node[0].tag) != _R + ("Seq" if seq else "Alt"):
        return _bad("invalid RDF container")
    container = node[0]
    if container.attrib.keys() - {_LANG} or _mixed(node) or _mixed(container):
        return _bad("qualified or mixed RDF container")
    language = container.get(_LANG, language)
    items = []
    for item in container:
        if _iri(item.tag) != _R + "li" or len(item) or item.attrib.keys() - {_LANG}:
            return _bad("invalid RDF item")
        tag = item.get(_LANG, language)
        if seq:
            literal = _literal(item.text or "", tag)
            if isinstance(literal, Unknown):
                return literal
            items.append(literal)
        elif not tag.isascii():
            return _bad("non-ASCII language tag")
        elif tag.lower() == "x-default":
            items.append(item.text or "")
    if seq:
        return tuple(items)
    if not items:
        return None
    return _scalar(items[0]) if len(set(items)) == 1 else _bad("conflicting defaults")


def _descriptions(root):
    """Direct document descriptions with their effective xml:lang."""
    language = root.get(_LANG, "")
    if root.tag == "{adobe:ns:meta/}xmpmeta":
        if len(root) != 1 or _mixed(root) or _BASE in root.attrib:
            raise ValueError("expected one XMP graph")
        root = root[0]
        language = root.get(_LANG, language)
    if _iri(root.tag) != _R + "RDF" or _mixed(root) or _BASE in root.attrib:
        raise ValueError("expected a document RDF graph")
    subject = None
    for node in root:
        if _iri(node.tag) != _R + "Description" or _mixed(node):
            raise ValueError("unsupported RDF subject")
        # Check each spelling before inferring an anonymous singleton.
        # Distinct XML attributes can denote the very same RDF term.
        about = None
        for name, value in node.attrib.items():
            if name == "about":
                continue
            if not name.startswith("{"):
                raise ValueError("unqualified attribute on RDF description")
            iri = _iri(name)
            if iri == _R + "about":
                if about is not None:
                    raise ValueError("duplicate RDF subject attribute")
                about = value
            elif name == _BASE or iri in _UNSUPPORTED:
                raise ValueError("ambiguous RDF document subject")
        # For legacy compatibility pdfacts accepts both spellings when their values agree (#734).
        legacy = node.get("about")
        if legacy is not None:
            if about is not None and about != legacy:
                raise ValueError("conflicting RDF subject attributes")
            about = legacy
        if about is None and len(root) != 1:
            raise ValueError("unidentified subject among multiple RDF descriptions")
        if subject is None:
            subject = about
        elif about != subject:
            raise ValueError("different subjects across RDF descriptions")
        yield node, node.get(_LANG, language)


def _properties(root):
    found = {}
    for description, language in _descriptions(root):
        entries = []
        for name, value in description.attrib.items():
            key = _KEYS.get(_iri(name))
            if key is not None:
                text = _literal(value, language)
                entries.append(
                    (key, (text,) if key == "creators" and isinstance(text, str) else text)
                )
        for child in description:
            key = _KEYS.get(_iri(child.tag))
            if key is not None:
                entries.append((key, _element(child, key, language)))
        for key, value in entries:
            if found.setdefault(key, value) != value:
                found[key] = _bad("conflicting XMP property")
    # Compare spellings first. Different malformed dates can yield equal
    # Unknown values, since their written bytes are outside that contract.
    for key, value in found.items():
        if key.endswith("_date") and isinstance(value, str):
            found[key] = _date(value)
    return found


def xmp_metadata(document: Document, max_bytes: int) -> XmpMetadata | None | Unknown:
    """Read the catalog XMP packet up to max_bytes decoded bytes."""
    if not isinstance(document, Document) or not _is_int(max_bytes):
        raise TypeError("expected a document and an integer max_bytes")
    if max_bytes < 0:
        raise ValueError("negative max_bytes")
    with document._access() as access:
        if access.qpdf_unknown is not None:
            return access.qpdf_unknown
        result = access.xmp_packet(max_bytes)
        if access.lost_a_value():
            return Unknown(UnknownReason.UNREADABLE, "QPDF warns while reading XMP")
    if result is None:
        return None
    packet, reason, detail = result
    if packet is None:
        return Unknown(reason, detail)
    try:
        properties = _properties(_parse(packet))
    except (ET.ParseError, ValueError, LookupError) as error:
        return _bad(str(error))
    return XmpMetadata(packet, **properties)


_PAIRS = {
    "title": "title",
    "author": "creators",
    "subject": "description",
    "keywords": "keywords",
    "creator": "creator_tool",
    "producer": "producer",
    "creation_date": "create_date",
    "modification_date": "modify_date",
    "trapped": "trapped",
}


def _equal(left, right):
    unknown = Unknown(UnknownReason.UNREADABLE, "incomplete metadata comparison")
    if isinstance(left, PdfDate) and isinstance(right, XmpDate):
        fields = (right.year, right.month, right.day, right.hour, right.minute, right.second)
        if left.utc_offset is None or right.utc_offset is None:
            for name, b in zip(
                ("year", "month", "day", "hour", "minute", "second"), fields, strict=True
            ):
                a = getattr(left, name)
                if a is not None and b is not None and a != b:
                    return False
            return unknown
        return left.instant() == PdfDate(
            right.written, *fields, right.utc_offset
        ).instant() and not (right.fraction or "").strip("0")
    if isinstance(left, (TextValue, Name)):
        left = left.text
    if isinstance(right, tuple):
        right = "; ".join(right)
    if isinstance(left, str) and isinstance(right, str):
        return normalize("NFC", left) == normalize("NFC", right)
    return unknown


def compare_metadata(
    info: DocumentInfo | None | Unknown, xmp: XmpMetadata | None | Unknown
) -> tuple[MetadataComparison, ...]:
    """Compare corresponding fields without preferring either store."""
    if not isinstance(info, (DocumentInfo, Unknown, type(None))) or not isinstance(
        xmp, (XmpMetadata, Unknown, type(None))
    ):
        raise TypeError("expected the results of document_info and xmp_metadata")
    result = []
    for field, key in _PAIRS.items():
        a = getattr(info, field, info)
        b = getattr(xmp, key, xmp)
        result.append(MetadataComparison(field, a, b, _equal(a, b)))
    return tuple(result)
