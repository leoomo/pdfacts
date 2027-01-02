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


def declared(encoding, codec="utf-8"):
    xml = (
        f"""<?xml version="1.0" encoding = '{encoding}'?>""" + packet(attrs='d:title="é"').decode()
    )
    if codec == "utf-8":
        return xml.encode()
    return ("\ufeff" + xml).encode(codec)


@pytest.mark.parametrize(
    "encoding,codec",
    [
        ("ISO-8859-1", "utf-8"),
        ("UTF-16", "utf-8"),
        ("not-an-encoding", "utf-8"),
        ("UTF-8", "utf-16-le"),
        ("UTF-16BE", "utf-16-le"),
        ("UTF-16LE", "utf-16-be"),
    ],
)
def test_conflicting_declarations_are_invalid(encoding, codec):
    result = xmp(declared(encoding, codec))
    assert isinstance(result, p.Unknown)
    assert result.reason is p.UnknownReason.INVALID
    title = next(c for c in p.compare_metadata(read(b"/Title <e9>"), result) if c.field == "title")
    assert isinstance(title.equal, p.Unknown)


@pytest.mark.parametrize(
    "encoding,codec",
    [
        ("utf-8", "utf-8"),
        ("UTF-16", "utf-16-le"),
        ("UTF-16BE", "utf-16-be"),
        ("utf-16le", "utf-16-le"),
    ],
)
def test_matching_declaration(encoding, codec):
    assert xmp(declared(encoding, codec)).title == "é"


@pytest.mark.parametrize(
    "instruction", [b'<?adobe-xap-filters esc="CRLF"?>', b"<?adobe-xap-filters?>"]
)
def test_adobe_filters_instruction_is_inert(instruction):
    raw = instruction + packet(attrs='p:Producer="Y"')
    value = xmp(raw)
    assert value.producer == "Y"
    assert value.packet == raw


@pytest.mark.parametrize(
    "instruction",
    [
        b"<?XPACKET ignored?>",
        b"<?xpAcKEt?>",
        b'<?Adobe-xap-filters esc="CRLF"?>',
        b"<?adobe-xap-filters-extra?>",
        b"<?other?>",
    ],
)
def test_pi_targets_must_match_exactly(instruction):
    assert xmp(instruction + packet()).reason is p.UnknownReason.INVALID


@pytest.mark.parametrize("attribute", ['r:resource="urn:unused"', 'r:nodeID="id"', 'r:value="x"'])
def test_nonliteral_properties_never_equal_empty_strings(attribute):
    body = f"""<p:Producer {attribute}/>
        <d:creator><r:Seq><r:li {attribute}/></r:Seq></d:creator>
        <d:title><r:Alt><r:li xml:lang="x-default" {attribute}/></r:Alt></d:title>"""
    value = xmp(packet(body, 'p:Keywords="kept"'))
    assert value.keywords == "kept"
    for field in (value.producer, value.creators, value.title):
        assert field.reason is p.UnknownReason.INVALID
    pairs = p.compare_metadata(read(b"/Producer () /Author () /Title ()"), value)
    for pair in pairs:
        if pair.field in ("producer", "author", "title"):
            assert isinstance(pair.equal, p.Unknown)


@pytest.mark.parametrize(
    "content",
    [
        "extra<r:Seq/>",
        "<r:Seq/>extra",
        "<r:Seq>extra<r:li>A</r:li></r:Seq>",
        "<r:Seq><r:li>A</r:li>extra</r:Seq>",
        '<r:Seq r:nodeID="id"/>',
        '<r:Seq><r:li r:parseType="Resource"/></r:Seq>',
    ],
)
def test_reject_mixed_and_qualified_containers(content):
    result = xmp(packet(f"<d:creator>{content}</d:creator>"))
    assert result.creators.reason is p.UnknownReason.INVALID


def test_empty_literals_are_distinct_from_resources():
    result = xmp(
        packet("""<p:Producer/>
        <d:creator> <r:Seq> <r:li/> </r:Seq> </d:creator>
        <d:title><r:Alt><r:li xml:lang="x-default"/></r:Alt></d:title>""")
    )
    assert result.producer == result.title == ""
    assert result.creators == ("",)


@pytest.mark.parametrize("top", [None, "Top"])
@pytest.mark.parametrize("wrapper", [False, True])
def test_nested_description_is_not_the_document(top, wrapper):
    attrs = 'r:about=""' + (' p:Producer="Top"' if top else "")
    raw = packet(
        '<q:Other xmlns:q="urn:synthetic"><r:Description p:Producer="Nested"/></q:Other>', attrs
    )
    if wrapper:
        raw = b'<w:xmpmeta xmlns:w="adobe:ns:meta/">' + raw + b"</w:xmpmeta>"
    assert xmp(raw).producer == top


@pytest.mark.parametrize("subject", ['r:about="urn:other"', 'r:nodeID="other"', 'r:ID="other"', ""])
def test_ambiguous_subjects_are_not_combined(subject):
    data = packet(attrs='r:about="" p:Producer="Top"').replace(
        b"</r:RDF>", f'<r:Description {subject} p:Keywords="Other"/></r:RDF>'.encode()
    )
    assert xmp(data).reason is p.UnknownReason.INVALID


UUID = "uuid:11111111-2222-4333-8444-555555555555"
OTHER_UUID = "uuid:11111111-2222-4333-8444-555555555556"


@pytest.mark.parametrize("wrapper", [False, True])
@pytest.mark.parametrize("attribute", ["r:about", "about"])
def test_four_descriptions_share_one_document_subject(wrapper, attribute):
    raw = packet(attrs=f'r:about="{UUID}" d:title="Title"').replace(
        b"</r:RDF>",
        f"""<r:Description {attribute}="{UUID}" p:Producer="Producer"/>
        <r:Description r:about="{UUID}" p:Keywords="Keywords"/>
        <r:Description {attribute}="{UUID}" x:CreatorTool="Tool"/></r:RDF>""".encode(),
    )
    if wrapper:
        raw = b'<w:xmpmeta xmlns:w="adobe:ns:meta/">' + raw + b"</w:xmpmeta>"
    value = xmp(raw)
    assert (value.title, value.producer, value.keywords, value.creator_tool) == (
        "Title",
        "Producer",
        "Keywords",
        "Tool",
    )


@pytest.mark.parametrize(
    "subject", [f'r:about="{UUID}"', f'about="{UUID}"', f'r:about="{UUID}" about="{UUID}"']
)
def test_single_named_document(subject):
    assert xmp(packet(attrs=f'{subject} p:Producer="Y"')).producer == "Y"


@pytest.mark.parametrize("other", [f'r:about="{OTHER_UUID}"', 'r:about=""', 'about=""', ""])
@pytest.mark.parametrize("first", [True, False])
def test_subject_must_agree_across_all_descriptions(other, first):
    a, b = f'r:about="{UUID}"', other
    if not first:
        a, b = b, a
    data = packet(attrs=f'{a} p:Producer="Y"').replace(
        b"</r:RDF>", f'<r:Description {b} p:Keywords="K"/></r:RDF>'.encode()
    )
    value = xmp(data)
    assert isinstance(value, p.Unknown) and value.reason is p.UnknownReason.INVALID


def test_named_subject_conflict_is_checked_after_the_second_description():
    data = packet(attrs=f'r:about="{UUID}" p:Producer="Y"').replace(
        b"</r:RDF>",
        f"""<r:Description about="{UUID}"/>
        <r:Description r:about="{OTHER_UUID}"/></r:RDF>""".encode(),
    )
    assert xmp(data).reason is p.UnknownReason.INVALID


def test_same_document_conflict_stays_local():
    data = packet(attrs='r:about="" p:Producer="Top"').replace(
        b"</r:RDF>", b'<r:Description r:about="" p:Producer="Other" p:Keywords="ok"/></r:RDF>'
    )
    value = xmp(data)
    assert value.producer.reason is p.UnknownReason.INVALID
    assert value.keywords == "ok"


def test_invalid_xmp_date_obeys_public_equality():
    value = xmp(packet(attrs='x:CreateDate="27" x:ModifyDate="28"'))
    a, b = value.create_date, value.modify_date
    assert a.written == b"27" and b.written == b"28"
    assert len({a, b, p.Unknown(a.reason, a.detail)}) == 1


@pytest.mark.parametrize("where", [b"<r:RDF", b"<r:Description"])
def test_explicit_base_can_redirect_an_empty_subject(where):
    data = packet(attrs='r:about="" p:Producer="other"').replace(
        where, where + b' xml:base="urn:elsewhere"'
    )
    assert xmp(data).reason is p.UnknownReason.INVALID


def test_preflight_validates_declaration_and_pi_before_parser(monkeypatch):
    from pdfacts.metadata import xmp as reader

    def unexpected(*args, **kwargs):
        pytest.fail("the XML parser must not start")

    monkeypatch.setattr(reader.ET, "XMLParser", unexpected)
    for data in (
        declared("ISO-8859-1"),
        declared("UTF-16LE", "utf-16-be"),
        b"<?XPACKET ignored?>" + packet(),
        b"<?xpAcKEt?>" + packet(),
    ):
        assert xmp(data).reason is p.UnknownReason.INVALID


@pytest.mark.parametrize("subject", ['about=""', 'about="" r:about=""', 'r:about="" about=""'])
def test_legacy_about_identifies_the_document(subject):
    data = packet(attrs=f'{subject} p:Producer="Y"').replace(
        b"</r:RDF>", b'<r:Description r:about="" p:Keywords="K"/></r:RDF>'
    )
    value = xmp(data)
    assert (value.producer, value.keywords) == ("Y", "K")


def test_lone_legacy_about_is_the_document():
    assert xmp(packet(attrs='about="" p:Producer="Y"')).producer == "Y"


@pytest.mark.parametrize(
    "attribute",
    [
        'about="" ID="other"',
        'about="" nodeID="other"',
        'about="" other="Y"',
        'ID="other"',
        'nodeID="other"',
        'resource="urn:other"',
        'parseType="Resource"',
        'type="urn:other"',
    ],
)
@pytest.mark.parametrize("explicit", ["", 'r:about=""'])
def test_ambiguous_or_unsupported_subject_attributes(attribute, explicit):
    value = xmp(packet(attrs=f'{attribute} {explicit} p:Producer="Y"'))
    assert isinstance(value, p.Unknown) and value.reason is p.UnknownReason.INVALID
    pairs = p.compare_metadata(read(b"/Producer (Y)"), value)
    assert isinstance(next(c.equal for c in pairs if c.field == "producer"), p.Unknown)


@pytest.mark.parametrize("qualified,legacy", [(UUID, ""), ("", UUID), (UUID, OTHER_UUID)])
def test_legacy_about_cannot_override_a_named_subject(qualified, legacy):
    attrs = f'r:about="{qualified}" about="{legacy}" p:Producer="Y"'
    assert xmp(packet(attrs=attrs)).reason is p.UnknownReason.INVALID


def test_anonymous_singleton_still_reads():
    assert xmp(packet(attrs='p:Producer="Y"')).producer == "Y"


@pytest.mark.parametrize("second", ["Two", "one", "One"])
def test_default_language_case_does_not_change_text_comparison(second):
    body = f"""<d:title><r:Alt><r:li xml:lang="x-default">One</r:li>
        <r:li xml:lang="X-DEFAULT">{second}</r:li></r:Alt></d:title>"""
    value = xmp(packet(body, 'p:Producer="kept"'))
    assert value.producer == "kept"
    pairs = p.compare_metadata(read(b"/Title (One)"), value)
    equal = next(c.equal for c in pairs if c.field == "title")
    if second == "One":
        assert value.title == "One" and equal is True
    else:
        assert value.title.reason is p.UnknownReason.INVALID
        assert isinstance(equal, p.Unknown)


@pytest.mark.parametrize("element", ["r:RDF", "r:Description", "d:description", "r:Alt", "r:li"])
def test_language_scope(element):
    raw = packet("<d:description><r:Alt><r:li>Text</r:li></r:Alt></d:description>")
    start = b"<" + element.encode()
    value = xmp(raw.replace(start, start + b' xml:lang="X-DeFaUlT"'))
    assert value.description == "Text"


def test_language_on_wrapper_and_local_overrides():
    raw = packet("""
        <d:title><r:Alt><r:li>Inherited</r:li>
          <r:li xml:lang="fr">Autre</r:li><r:li xml:lang="">Reset</r:li></r:Alt></d:title>
        <d:description xml:lang="fr"><r:Alt><r:li>Ignore</r:li>
          <r:li xml:lang="X-DEFAULT">Local</r:li></r:Alt></d:description>
        <p:Producer xml:lang="">Literal</p:Producer>
        <d:creator><r:Seq xml:lang=""><r:li>A</r:li></r:Seq></d:creator>
    """)
    value = xmp(
        b'<w:xmpmeta xmlns:w="adobe:ns:meta/" xml:lang="x-default">' + raw + b"</w:xmpmeta>"
    )
    assert value.title == "Inherited" and value.description == "Local"
    assert value.producer == "Literal" and value.creators == ("A",)


@pytest.mark.parametrize("element", ["r:RDF", "r:Description"])
def test_inherited_qualifiers_on_simple_values_are_local(element):
    raw = packet(
        """<p:Producer>Y</p:Producer>
        <d:creator><r:Seq><r:li>A</r:li></r:Seq></d:creator>
        <p:Keywords xml:lang="">kept</p:Keywords>""",
        'x:CreatorTool="Z"',
    )
    start = b"<" + element.encode()
    value = xmp(raw.replace(start, start + b' xml:lang="x-default"'))
    for field in (value.producer, value.creator_tool, value.creators):
        assert field.reason is p.UnknownReason.INVALID
    assert value.keywords == "kept"


def test_differing_invalid_dates_do_not_select_a_spelling():
    raw = packet(
        "<x:CreateDate>bad2</x:CreateDate><x:ModifyDate>bad1</x:ModifyDate>",
        'x:CreateDate="bad1" x:ModifyDate="bad1"',
    )
    value = xmp(raw)
    assert value.packet == raw
    assert value.create_date.reason is p.UnknownReason.INVALID
    assert not hasattr(value.create_date, "written")
    assert value.modify_date.written == b"bad1"


RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
PDF = "http://ns.adobe.com/pdf/1.3/"


@pytest.mark.parametrize(
    "term,cut",
    [(name, i) for name in ("about", "ID", "nodeID") for i in range(1, len(name))],
)
@pytest.mark.parametrize("explicit", ["", 'r:about=""'])
def test_split_subject_cannot_hide_a_conflict(term, cut, explicit):
    attrs = f'xmlns:q="{RDF}{term[:cut]}" q:{term[cut:]}="urn:other" {explicit} p:Producer="Y"'
    data = packet(attrs=attrs)
    if term == "about" and not explicit:
        assert xmp(data).producer == "Y"
        data = data.replace(b"</r:RDF>", b'<r:Description r:about=""/></r:RDF>')
    value = xmp(data)
    assert isinstance(value, p.Unknown) and value.reason is p.UnknownReason.INVALID
    pairs = p.compare_metadata(read(b"/Producer (Y)"), value)
    assert isinstance(next(c.equal for c in pairs if c.field == "producer"), p.Unknown)


def test_same_subject_attribute_cannot_appear_twice():
    attrs = f'xmlns:q="{RDF}a" q:bout="" r:about="" p:Producer="Y"'
    assert xmp(packet(attrs=attrs)).reason is p.UnknownReason.INVALID


@pytest.mark.parametrize("form", ["attribute", "element"])
@pytest.mark.parametrize("text", ["X", "Y"])
def test_split_producer_compares_by_iri(form, text):
    attrs = f'xmlns:q="{PDF}P" r:about="" p:Producer="Y" p:Keywords="kept"'
    body = ""
    if form == "attribute":
        attrs += f' q:roducer="{text}"'
    else:
        body = f"<q:roducer>{text}</q:roducer>"
    value = xmp(packet(body, attrs))
    assert value.keywords == "kept"
    pairs = p.compare_metadata(read(b"/Producer (Y)"), value)
    equal = next(c.equal for c in pairs if c.field == "producer")
    if text == "X":
        assert value.producer.reason is p.UnknownReason.INVALID
        assert isinstance(equal, p.Unknown)
    else:
        assert value.producer == "Y" and equal is True


def test_unrelated_extension_iris_remain_unrelated():
    raw = packet("<q:roducer>X</q:roducer>", 'xmlns:q="urn:other:P" q:bout="other" p:Producer="Y"')
    assert xmp(raw).producer == "Y"


@pytest.mark.parametrize("tag", ["RDF", "Description", "Alt", "Seq", "li"])
def test_split_rdf_syntax(tag):
    body = """<d:title><r:Alt><r:li xml:lang="x-default">One</r:li></r:Alt></d:title>
        <d:creator><r:Seq><r:li>A</r:li></r:Seq></d:creator>"""
    xml = packet(body).decode().replace("r:" + tag, "q:" + tag[1:])
    xml = xml.replace("xmlns:r=", f'xmlns:q="{RDF}{tag[0]}" xmlns:r=')
    value = xmp(xml.encode())
    assert value.title == "One" and value.creators == ("A",)


def test_split_mapped_names_and_empty_subject():
    bases = {"d": "http://purl.org/dc/elements/1.1/", "p": PDF, "x": "http://ns.adobe.com/xap/1.0/"}
    attrs = [f'xmlns:q="{RDF}ab" q:out=""']
    for i, (name, value) in enumerate(PROPS.items()):
        prefix, local = name.split(":")
        attrs.append(f'xmlns:n{i}="{bases[prefix]}{local[0]}" n{i}:{local[1:]}="{value}"')
    result = xmp(packet(attrs=" ".join(attrs)))
    assert result.title == "Title" and result.creators == ("A",) and result.description == "Subject"
    assert result.keywords == "k" and result.producer == "P" and result.trapped == "True"
    assert result.creator_tool == "T"
    assert result.create_date.written == b"2027-01-02T09:00:00+01:00"
    assert result.modify_date.written == b"2027-01-02T08:00:00Z"
    assert result.metadata_date.written == b"2027-01-02"


def test_longer_iri_with_same_start_is_not_a_subject_attribute():
    value = xmp(packet(attrs=f'xmlns:q="{RDF}about" q:Extra="unrelated" p:Producer="Y"'))
    assert value.producer == "Y"
