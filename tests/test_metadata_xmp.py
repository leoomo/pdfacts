"""Synthetic XML packets with independently chosen metadata."""

import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_metadata_info import read

PROPS = {
    "d:title": "Title",
    "d:creator": "A",
    "d:description": "Subject",
    "p:Keywords": "k",
    "p:Producer": "P",
    "p:Trapped": "True",
    "x:CreatorTool": "T",
    "x:CreateDate": "2027-01-02T09:00:00+01:00",
    "x:ModifyDate": "2027-01-02T08:00:00Z",
    "x:MetadataDate": "2027-01-02",
}


def packet(body="", attrs=""):
    return f"""<?xpacket begin=""?><r:RDF xmlns:r="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    xmlns:d="http://purl.org/dc/elements/1.1/" xmlns:p="http://ns.adobe.com/pdf/1.3/"
    xmlns:x="http://ns.adobe.com/xap/1.0/"><r:Description {attrs}>{body}</r:Description>
    </r:RDF>   <?xpacket end="w"?>""".encode()


def xmp(data, bound=50000, subtype=b"XML"):
    entry = b"/Metadata 4 0 R" if data is not None else b""
    pdf = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R " + entry + b" >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 200] >>",
            4: stream(data or b"", b"/Type /Metadata /Subtype /" + subtype)
            if subtype
            else b"<< >>",
        },
        1,
    )
    with p.open(pdf) as doc:
        return p.xmp_metadata(doc, bound)


@pytest.mark.parametrize("attributes", [True, False])
def test_properties(attributes):
    if attributes:
        data = packet(attrs=" ".join(f'{key}="{v}"' for key, v in PROPS.items()))
    else:
        body = ""
        for key, value in PROPS.items():
            if key == "d:creator":
                value = "<r:Seq><r:li>A</r:li><r:li>B</r:li></r:Seq>"
            elif key.startswith("d:"):
                value = f'<r:Alt><r:li xml:lang="x-default">{value}</r:li></r:Alt>'
            body += f"<{key}>{value}</{key}>"
        data = packet(body)
    value = xmp(data, len(data))
    assert value.packet == data
    assert (
        value.title,
        value.description,
        value.keywords,
        value.creator_tool,
        value.producer,
        value.trapped,
    ) == ("Title", "Subject", "k", "T", "P", "True")
    assert value.creators == (("A",) if attributes else ("A", "B"))
    assert value.metadata_date.utc_offset is None
    assert value.modify_date.year == 2027
    if not attributes:
        info = read(
            b"/Title (Title) /Author (A; B) /CreationDate (D:20270102080000Z) /Trapped /True"
        )
        pairs = {c.field: c.equal for c in p.compare_metadata(info, value)}
        assert len(pairs) == 9
        for key in ("title", "author", "creation_date", "trapped"):
            assert pairs[key] is True


@pytest.mark.parametrize(
    "bad",
    [
        b'<!DOCTYPE a [<!ENTITY x "a">]><a/>',
        b'<!DOCTYPE a SYSTEM "file:///never"><a/>',
        b'<!DOCTYPE a [<!ENTITY x SYSTEM "https://example.invalid/">]><a>&x;</a>',
        b'<a xmlns="http://www.w3.org/2001/XInclude"><include href="file:///never"/></a>',
        b"<a>" * 70 + b"</a>" * 70,
        b"<a>\xff</a>",
    ],
)
def test_invalid(bad):
    assert xmp(bad).reason is p.UnknownReason.INVALID


def test_shape_and_limit():
    assert xmp(None) is None
    assert xmp(packet(), subtype=b"").reason is p.UnknownReason.INVALID
    assert xmp(packet(), subtype=b"Other").reason is p.UnknownReason.INVALID
    assert isinstance(xmp(packet(), len(packet()) - 1), p.Unknown)
    with pytest.raises(TypeError):
        xmp(packet(), True)
    with pytest.raises(ValueError):
        xmp(packet(), -1)


def test_conflict_and_comparison():
    v = xmp(
        packet(
            "<p:Producer>Y</p:Producer>",
            'p:Producer="X" d:title="Other" x:CreateDate="2027-01-02T08:00:00"',
        )
    )
    assert v.producer.reason is p.UnknownReason.INVALID
    pairs = {
        c.field: c.equal
        for c in p.compare_metadata(read(b"/Title (Title) /CreationDate (D:20270102080000Z)"), v)
    }
    assert pairs["title"] is False
    assert isinstance(pairs["creation_date"], p.Unknown)


def test_rejected_before_parser(monkeypatch):
    from pdfacts.metadata import xmp as reader

    def unexpected(*args, **kwargs):
        pytest.fail("the XML parser must not start")

    monkeypatch.setattr(reader.ET, "XMLParser", unexpected)
    for packet_bytes in (
        '<!DOCTYPE a SYSTEM "file:///never"><a/>'.encode("utf-16"),
        b'<?xml-stylesheet href="https://example.invalid/"?><a/>',
        b'<a xmlns:i="http://www.w3.org/2001/XInclude"><i:include href="file:///never"/></a>',
        b'<!ENTITY secret SYSTEM "file:///never">',
    ):
        assert xmp(packet_bytes).reason is p.UnknownReason.INVALID


def test_only_nfc():
    info = read(b"/Title <e9> /Subject (A) /Author (B)")
    value = xmp(packet(attrs='d:title="e\u0301" d:description=" A" d:creator="b"'))
    pairs = {c.field: c.equal for c in p.compare_metadata(info, value)}
    assert pairs["title"] is True
    assert pairs["subject"] is False
    assert pairs["author"] is False
    assert isinstance(pairs["producer"], p.Unknown)
