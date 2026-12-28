"""Static text roles on synthetic tagged forms. No action is run."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build
from test_flatten_static_blank import snapshot
from test_static_pipeline import BLUE, nested, packed_form


def roles(name=b"Body#20text", target=b"/P"):
    o = nested()
    o[21] = o[21].replace(b"R#C3#B4le", name)
    o[22] = b"<< /" + name + b" " + target + b" /Unused#20heading /H2 >>"
    return o


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "key,decoded,target",
    [
        (b"Body#20text", "Body text", b"/P"),
        (b"Two#20#20spaces", "Two  spaces", b"/Span"),
        (b"#20A#20", " A ", b"/H1"),
        (b"R#c3#b4le#20A", "Rôle A", b"/H6"),
        (b"A#23#20B", "A# B", b"/Sect"),
        (b"A" * 126 + b"#20", "A" * 126 + " ", b"/H"),
        (b"#41" * 83 + b"#20AB", "A" * 83 + " AB", b"/P"),
    ],
)
def test_role_bytes_survive_with_their_exact_declared_target(packed, key, decoded, target):
    o = roles(key, target)
    data = packed_form(o) if packed else build(o, 1)
    result = snapshot(data)
    assert data == (packed_form(o) if packed else build(o, 1))
    assert result == snapshot(data)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        tree = copy.Root.StructTreeRoot
        assert bytes(tree.K.S) == b"/" + decoded.encode()
        assert {k: bytes(v) for k, v in tree.RoleMap.items()} == {
            "/" + decoded: target,
            "/Unused heading": b"/H2",
        }
        assert tree.K.K == 0 and tree.K.Pg.objgen == copy.pages[0].obj.objgen
        assert tree.ParentTree.Nums[1][0].objgen == tree.K.objgen
        assert copy.pages[0].Resources.XObject.PdfactsW0.read_bytes() == BLUE
        assert "/Annots" not in copy.pages[0].obj and "/AcroForm" not in copy.Root
        assert not copy.get_warnings()


def test_equivalent_escapes_do_not_merge_distinct_roles():
    o = roles()
    o[21] = o[21].replace(b"Body#20text", b"#42ody#20text")
    o[22] = o[22].replace(b" >>", b" /Body#20#20text /H3 /Bodytext /H4 >>")
    with q.open(io.BytesIO(snapshot(packed_form(o)).data)) as copy:
        tree = copy.Root.StructTreeRoot
        assert bytes(tree.K.S) == b"/Body text"
        assert tree.RoleMap["/Body text"] == q.Name.P
        assert tree.RoleMap["/Body  text"] == q.Name.H3
        assert tree.RoleMap["/Bodytext"] == q.Name.H4


@pytest.mark.parametrize(
    "name",
    [
        b"#20#20",
        b"A#20#09B",
        b"A#20#00B",
        b"A#20#7FB",
        b"A#20#FF",
        b"A#20#2",
        b"A#20#GG",
        b"A#20#EF#BF#BD",
        b"A" * 127 + b"#20",
        b"#41" * 83 + b"#20ABC",
    ],
)
def test_ambiguous_or_excessive_text_role(name):
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed_form(roles(name)))


@pytest.mark.parametrize(
    "number,old,new",
    [
        (21, b"Body#20text", b"Body#20Text"),
        (21, b"Body#20text", b"Body#20#20text"),
        (22, b"/P ", b"/Form "),
        (22, b"/P ", b"/Link "),
        (22, b"/P ", b"/Undeclared "),
        (22, b"/P ", b"/Span /Span /P "),
        (22, b"/P ", b"/P /#42ody#20text /P "),
        (22, b"/P ", b"/P /Other /Body#20text "),
        (22, b"/H2", b"/Unknown"),
        (22, b"/H2", b"25 0 R"),
        (20, b"/RoleMap 22 0 R", b"/RoleMap << /Body#20text /P >>"),
        (1, b"/Pages", b"/Extra 22 0 R /Pages"),
        (3, b"/Resources << >>", b"/Resources << /Other#20key /P >>"),
        (21, b"/K 0", b"/K 0 /Other /Body#20text"),
        (21, b"/Layout", b"/Body#20text"),
        (10, b"/JavaScript", b"/Body#20text"),
        (14, b"/Ch ", b"/Body#20text "),
    ],
)
def test_only_verified_structure_slots_qualify(number, old, new):
    o = roles()
    assert old in o[number]
    o[number] = o[number].replace(old, new, 1)
    if new == b"25 0 R":
        o[25] = b"/H2"
    for data in (build(o, 1), packed_form(o)):
        with pytest.raises(p.FlattenFailedError):
            snapshot(data)


@pytest.mark.parametrize("slot", ["element", "unused", "both"])
def test_verify_the_saved_element_and_every_mapping(monkeypatch, slot):
    write = QpdfDocument.write_flattened
    calls = []

    def changed(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data)) as doc:
            tree = doc.Root.StructTreeRoot
            if slot == "unused":
                tree.RoleMap["/Unused heading"] = q.Name.H3
            else:
                tree.K.S = q.Name("/Unused heading")
                if slot == "both":
                    tree.RoleMap["/Unused heading"] = q.Name.P
            out = io.BytesIO()
            doc.save(out)
        calls.append(True)
        return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(roles(), 1))
    assert calls == [True]
