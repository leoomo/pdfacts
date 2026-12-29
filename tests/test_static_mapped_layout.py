"""One-hop text role bindings on byte-built detached paragraphs (#616)."""

import io
import json
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_static_blank import snapshot
from test_flatten_tagged import MARKED
from test_gate_static_acceptance import gate
from test_static_detached_layout import ATTR, TEXT, layout, packed


def mapped(name=b"CopyText", section=b"BookSection"):
    o = layout()
    o[20] = o[20].replace(b"/RoleMap << /Intro /P >>", b"/RoleMap 60 0 R")
    o[51] = o[51].replace(b"/S /P", b"/S /" + name)
    o[52] = o[52].replace(b"/Sect", b"/" + section)
    o[60] = b"<< /Intro /P /" + name + b" /P /" + section + b" /Sect >>"
    return o


def encode(o, pack=True):
    return packed(o, extra=(60,)) if pack else build(o, 1)


@pytest.fixture(scope="module")
def literal_copy():
    return snapshot(build(layout(), 1))


@pytest.mark.parametrize("pack", [False, True])
@pytest.mark.parametrize(
    "name,expected",
    [
        (b"CopyText", b"CopyText"),
        (b"Left#20#20side", b"Left  side"),
        (b"R#C3#B4le#20A", "Rôle A".encode()),
    ],
)
def test_preserve_both_written_bindings_on_original_path(pack, name, expected):
    o = mapped(name, b"Top#20Level")
    # Equivalent name escapes on the element and in the map.
    o[60] = o[60].replace(b"/Top", b"/#54op").replace(b"/P /#54op", b"/#50 /#54op")
    data = encode(o, pack)
    answer = snapshot(data)
    assert answer == snapshot(data)
    assert answer.static_loss.detached_layout_paragraphs == 1
    assert expected not in repr(answer.static_loss).encode()
    gate.verify_placements(data, answer)
    with q.open(io.BytesIO(answer.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        assert tree.RoleMap.is_indirect
        assert {k.encode(): bytes(v) for k, v in tree.RoleMap.items()} == {
            b"/Intro": b"/P",
            b"/" + expected: b"/P",
            b"/Top Level": b"/Sect",
        }
        page = doc.pages[0].obj
        row = tree.ParentTree.Nums[1]
        span = row[2]
        para = span.P
        assert span.S == q.Name.Span and span.Pg.objgen == page.objgen
        assert span.K == 2 and span.C == q.Name.Body and para.K.objgen == span.objgen
        assert para.A.is_indirect and para.A.TextAlign == q.Name.Center
        assert bytes(para.S) == b"/" + expected and bytes(para.P.S) == b"/Top Level"
        assert para.P.K.objgen == para.objgen and "/P" not in para.P
        assert [node.S for node in tree.K.K] == [
            q.Name.P,
            q.Name.Form,
            q.Name.Intro,
            q.Name.Link,
            q.Name.Form,
        ]
        assert page.Contents[1].read_raw_bytes() == MARKED + b" " + TEXT
        assert not doc.get_warnings()


@pytest.mark.parametrize("second_role", [b"/P", b"/CopyText"])
def test_two_paragraphs_share_section_and_warning(capsys, second_role):
    import static_review

    o = mapped()
    o[6] = stream(MARKED + b" " + TEXT + b" " + TEXT.replace(b"/Span << /MCID 2", b"/P << /MCID 3"))
    o[31] = b"[null 22 0 R 50 0 R 54 0 R]"
    o[52] = b"<< /S /BookSection /K [55 0 R 51 0 R] >>"
    o[54] = b"<< /S /Span /P 55 0 R /Pg 3 0 R /K 3 >>"
    o[55] = b"<< /S " + second_role + b" /P 52 0 R /A 56 0 R /K 54 0 R >>"
    o[56] = ATTR
    data = encode(o)
    result = snapshot(data)
    assert result.static_loss.detached_layout_paragraphs == 2
    gate.verify_placements(data, result)
    assert static_review.review(data, result.data, as_json=True) == 0
    text = capsys.readouterr().out
    summary = json.loads(text)
    assert summary["loss"]["detached_layout_paragraphs"] == 2
    assert any("may skip" in msg for msg in summary["warnings"])
    assert all(value not in text for value in ("CopyText", "BookSection", "sample"))


@pytest.mark.parametrize("section", [True, False])
def test_literal_enclosing_section_and_no_section(section):
    o = mapped()
    o[52] = b"<< /S /Sect /K 51 0 R >>"
    if not section:
        o[51] = o[51].replace(b"/P 52 0 R", b"")
        del o[52]
    data = build(o, 1)
    result = snapshot(data)
    assert result.static_loss.detached_layout_paragraphs == 1
    gate.verify_placements(data, result)


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_mapping_stays_static(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(encode(mapped())).add(op).apply()


@pytest.mark.parametrize(
    "name",
    [
        b"Art",
        b"Document",
        b"DocumentFragment",
        b"Caption",
        b"Figure",
        b"Span",
        b"Link",
        b"Form",
        b"Artifact",
        b"TD",
        b"H",
        b"H6",
        b"H11",
        b"Title",
        b"Strong",
        b"FENote",
        b"Ruby",
        b"#4Cink",
    ],
)
def test_standard_role_is_not_a_custom_paragraph_or_section(name, literal_copy):
    for o in (mapped(name), mapped(section=name)):
        data = encode(o)
        with pytest.raises(p.FlattenFailedError):
            snapshot(data)
        with pytest.raises(gate.VerificationError, match="layout"):
            gate.verify_placements(data, literal_copy)


@pytest.mark.parametrize(
    "n,old,new,extra",
    [
        (60, b"/CopyText /P", b"/CopyText /Other /Other /P", None),
        (60, b"/CopyText /P", b"/CopyText /P /Other /CopyText", None),
        (60, b"/CopyText /P", b"/CopyText /P /P /Span", None),
        (60, b"/CopyText /P", b"/CopyText /P /P null", None),
        (60, b"/CopyText /P", b"/CopyText 61 0 R", b"/P"),
        (60, b"/CopyText /P", b"/CopyText /Sect", None),
        (60, b"/CopyText /P", b"/CopyText /P /Other 61 0 R", b"/CopyText"),
        (60, b"/BookSection /Sect", b"/BookSection /Other /Other /Sect", None),
        (60, b"/BookSection /Sect", b"/BookSection 61 0 R", b"/Sect"),
        (60, b"/CopyText", b"/Copytext", None),
        (51, b"/CopyText", b"61 0 R", b"/CopyText"),
        (52, b"/BookSection", b"61 0 R", b"/BookSection"),
        (52, b"/K", b"/NS << >> /K", None),
        (51, b"/K", b"/NS << >> /K", None),
        (51, b"/A", b"/C /Body /A", None),
        (20, b"/RoleMap", b"/Namespaces [] /RoleMap", None),
        (20, b"/RoleMap", b"/NS << >> /RoleMap", None),
        (20, b"/RoleMap", b"/RoleMapNS << >> /RoleMap", None),
        (50, b"/Pg 3", b"/Pg 4", None),
        (50, b"/Span", b"/AliasSpan", None),
        (53, b"/O", b"/AA << >> /O", None),
    ],
)
def test_unproved_roles_and_owners_rejected_on_input_and_in_gate(n, old, new, extra, literal_copy):
    o = mapped()
    assert old in o[n]
    o[n] = o[n].replace(old, new, 1)
    if extra:
        o[61] = extra
    if n == 50 and new == b"/AliasSpan":
        o[60] = o[60].replace(b">>", b"/AliasSpan /Span >>")
    data = encode(o)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    with pytest.raises(gate.VerificationError, match="layout"):
        gate.verify_placements(data, literal_copy)


@pytest.mark.parametrize("alias", ["direct", "unused", "reachable", "layout", "paragraph"])
def test_role_map_and_layout_must_have_single_owners(alias, literal_copy):
    o = mapped()
    if alias == "direct":
        o[20] = o[20].replace(b"60 0 R", o.pop(60))
    elif alias == "reachable":
        o[1] = o[1].replace(b"/Pages", b"/Other 60 0 R /Pages")
    else:
        o[62] = b"[ %d 0 R ]" % {"unused": 60, "layout": 53, "paragraph": 51}[alias]
    data = build(o, 1)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    with pytest.raises(gate.VerificationError, match="layout"):
        gate.verify_placements(data, literal_copy)


def test_duplicate_decoded_mapping_key_is_not_a_second_binding():
    o = mapped()
    o[60] = o[60].replace(b"/CopyText /P", b"/CopyText /P /#43opyText /P")
    data = encode(o)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    valid = snapshot(encode(mapped()))
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, valid)


@pytest.mark.parametrize("target", ["paragraph", "section", "unused", "both", "literal"])
def test_same_count_saved_substitution_is_not_the_plan(monkeypatch, target):
    o = mapped()
    data = encode(o)
    if target in ("paragraph", "both"):
        o[51] = o[51].replace(b"CopyText", b"OtherText")
        o[60] = o[60].replace(b"CopyText", b"OtherText")
    if target in ("section", "both"):
        o[52] = o[52].replace(b"BookSection", b"NewSection")
        o[60] = o[60].replace(b"BookSection", b"NewSection")
    if target == "unused":
        o[60] = o[60].replace(b">>", b"/Spare /P >>")
    if target == "literal":
        o[51] = o[51].replace(b"/S /CopyText", b"/S /P")
    other = snapshot(encode(o))
    assert other.static_loss.detached_layout_paragraphs == 1
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, other)
    write = QpdfDocument.write_flattened
    monkeypatch.setattr(
        QpdfDocument, "write_flattened", lambda *args: replace(write(*args), data=other.data)
    )
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


@pytest.mark.parametrize("slot", [51, 60])
def test_written_size_checked_on_both_custom_name_slots(slot):
    o = mapped(b"A" * 85)
    o[slot] = o[slot].replace(b"A" * 85, b"#41" * 85)
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o))


@pytest.mark.parametrize("key", [b"", b"A" * 128, b"Bad#ZZ", b"Bad#20#EF#BF#BD"])
def test_empty_overlong_or_malformed_role(key):
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(mapped(key)))
