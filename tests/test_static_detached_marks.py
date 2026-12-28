"""Constructed marked text outside the logical order (#411)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_static_blank import snapshot
from test_flatten_tagged import MARKED
from test_static_navigation import linked_form

PARAGRAPHS = (
    MARKED
    + b" /Figure << /MCID 2 >> BDC EMC"
    + b" /P << /MCID 3 >> BDC EMC /P << /MCID 4 >> BDC EMC"
    + b" /P << /MCID 5 >> BDC EMC /Span << /MCID 6 >> BDC EMC"
)


def detached():
    o = linked_form()
    o[20] = o[20].replace(
        b"/RoleMap <<",
        b"/ClassMap << /Body << /O /Layout /LineHeight 12 >> >>"
        b" /RoleMap << /Section /Sect /BodyText /P",
    )
    o[6] = stream(PARAGRAPHS)
    o[31] = b"[null 22 0 R 51 0 R 54 0 R 54 0 R 55 0 R 58 0 R]"
    o[54] = b"<< /S /BodyText /C /Body /Pg 3 0 R /P 56 0 R /K [4 3] >>"
    o[55] = b"<< /S /Span /Pg 3 0 R /P 57 0 R /K 5 >>"
    o[56] = b"<< /S /Section /K [57 0 R 54 0 R] >>"
    o[57] = b"<< /S /P /C /Body /P 56 0 R /K 55 0 R >>"
    o[58] = b"<< /S /Span /Pg 3 0 R /K 6 >>"
    return o


def source(o, packed):
    if not packed:
        return build(o, 1)
    # The packed builder reserves 7 and 8 for its two containers.
    o = o.copy()
    o[60] = o.pop(7)
    o[61] = o.pop(8)
    o[3] = o[3].replace(b"7 0 R", b"60 0 R")
    o[5] = o[5].replace(b"8 0 R", b"61 0 R")
    members = [(n, o.pop(n)) for n in (20, 31, 54, 55, 56, 57, 58)]
    return build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [False, True])
def test_parent_slots_bind_text_and_ancestors_without_repair(packed):
    data = source(detached(), packed)
    saved = snapshot(data)
    assert saved == snapshot(data)
    assert saved.static_loss.retained_links == 2
    with q.open(io.BytesIO(saved.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        row = tree.ParentTree.Nums[1]
        assert row[2].S == q.Name.Figure
        assert row[3].objgen == row[4].objgen and list(row[3].K) == [4, 3]
        assert tree.RoleMap[str(row[3].S)] == q.Name.P
        assert tree.ClassMap[str(row[3].C)].LineHeight == 12
        top = row[3].P
        assert "/P" not in top and top.S == q.Name.Section
        assert [c.objgen for c in top.K] == [row[5].P.objgen, row[3].objgen]
        assert row[5].P.K.objgen == row[5].objgen and row[5].P.P.objgen == top.objgen
        assert row[6].K == 6 and "/P" not in row[6]
        assert all(row[k].Pg.objgen == doc.pages[0].obj.objgen for k in range(3, 7))
        assert [x.S for x in tree.K.K] == [
            q.Name.P,
            q.Name.Form,
            q.Name.Intro,
            q.Name.Link,
            q.Name.Form,
        ]
        assert tree.K.K[4].K.MCID == 7 and row[7].objgen == tree.K.K[4].objgen
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "number,old,new",
    [
        (54, b"4 3", b"4 4"),
        (54, b"4 3", b"4"),
        (54, b"4 3", b"4 3 1"),
        (54, b"/Pg 3", b"/Pg 4"),
        (54, b"/P 56", b"/P 21"),
        (54, b"/C /Body", b"/C /Absent"),
        (54, b"/BodyText", b"/Form"),
        (54, b"/S", b"/AA << >> /S"),
        (54, b"/C", b"/Type /OBJR /C"),
        (55, b"/P 57", b"/P 56"),
        (55, b"/K 5", b"/K << /Type /OBJR /Obj 11 0 R >>"),
        (56, b"/S", b"/P 57 0 R /S"),
        (56, b"57 0 R", b"54 0 R"),
        (56, b"57 0 R", b"22 0 R"),
        (56, b"57 0 R", b""),
        (56, b"/Section", b"/Link"),
        (58, b"/K", b"/P null /K"),
        (20, b"/BodyText /P", b"/BodyText /Form"),
        (20, b"/Section /Sect", b"/Section /BodyText"),
        (20, b"/Intro", b"/Span /Link /Intro"),
        (31, b"55 0 R", b"54 0 R"),
        (58, b"/Span", b"/Unknown"),
    ],
)
def test_no_guessing_detached_bindings(number, old, new):
    o = detached()
    assert old in o[number]
    o[number] = o[number].replace(old, new, 1)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("ref", [54, 55, 56, 57, 58])
def test_extra_incoming_reference_even_from_an_unused_array(packed, ref):
    o = detached()
    o[59] = b"[%d 0 R]" % ref
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(o, packed))


@pytest.mark.parametrize(
    "replacement",
    [
        b"",
        b"/Artifact << /MCID 3 >> BDC EMC",
        b"/Figure << /MCID 3 >> BDC EMC",
        b"/P << /MCID 4 >> BDC EMC",
    ],
)
def test_require_physical_text_mark(replacement):
    o = detached()
    o[6] = stream(PARAGRAPHS.replace(b"/P << /MCID 3 >> BDC EMC", replacement))
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_only_static_accepts_detached_text(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(detached(), 1)).add(op).apply()


def test_reordered_saved_children_are_detected(monkeypatch):
    write = QpdfDocument.write_flattened
    calls = []

    def changed(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data)) as doc:
            parent = doc.Root.StructTreeRoot.ParentTree.Nums[1][3].P
            parent.K = q.Array(list(parent.K)[::-1])
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            calls.append(True)
            return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(detached(), 1))
    assert calls == [True]


@pytest.mark.parametrize("depth", [24, 25])
def test_parent_and_child_walk_have_the_same_depth_limit(depth):
    o = detached()
    o[58] = o[58].replace(b"/K 6", b"/P 100 0 R /K 6")
    for at in range(depth):
        parent = b"" if at == depth - 1 else b"/P %d 0 R " % (101 + at)
        child = 58 if at == 0 else at + 99
        o[100 + at] = b"<< /S /Sect " + parent + b"/K %d 0 R >>" % child
    if depth == 24:
        assert snapshot(build(o, 1)).static_loss.retained_links == 2
    else:
        with pytest.raises(p.FlattenFailedError, match="detached page mark"):
            snapshot(build(o, 1))


def test_a_parent_array_does_not_make_an_unmarked_slot_real():
    o = detached()
    o[6] = stream(PARAGRAPHS.replace(b"/Span << /MCID 6 >> BDC EMC", b""))
    with pytest.raises(p.FlattenFailedError, match="missing marked page content"):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "number,old,new",
    [
        (1, b"/Pages", b"/Extra 31 0 R /Pages"),
        (20, b"/LineHeight", b"/Unknown true /LineHeight"),
        (20, b"/O /Layout", b"/O /Table"),
        (20, b"/Section /Sect", b"/Section /Sect /Link /Sect"),
    ],
)
def test_shared_row_or_unverified_role_and_class(number, old, new):
    o = detached()
    assert old in o[number]
    o[number] = o[number].replace(old, new, 1)
    if b"/Link" in new:
        o[56] = o[56].replace(b"/Section", b"/Link")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
