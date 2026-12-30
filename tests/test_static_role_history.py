"""Synthetic structure elements in old saves. No actions are run."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build_with_object_stream, stream
from test_flatten_static_blank import snapshot
from test_static_pipeline import BLUE
from test_static_role_keys import roles


def _replace(data, slot, value, number, packed):
    """Replace one slot in a new save without changing its storage kind."""
    prev = int(data.rsplit(b"startxref", 1)[1].split()[0])
    if packed:
        header = b"%d 0 " % slot
        value = stream(header + value, b"/Type /ObjStm /N 1 /First %d" % len(header))
    body = data + b"%d 0 obj\n%s\nendobj\n" % (number if packed else slot, value)
    xref = number + int(packed)
    entries = [(1, len(data)), (1, len(body))]
    if packed:
        entries.insert(0, (2, number))
    rows = b"".join(bytes([kind]) + offset.to_bytes(4, "big") + b"\0" for kind, offset in entries)
    table = stream(
        rows,
        b"/Type /XRef /Size %d /Root 1 0 R /Prev %d /Index [%d 1 %d %d] /W [1 4 1]"
        % (xref + 1, prev, slot, number, xref - number + 1),
    )
    return body + b"%d 0 obj\n%s\nendobj\nstartxref\n%d\n%%%%EOF\n" % (xref, table, len(body))


def history(packed, old, *, key=b"Body#20text", slot=21, middle=None):
    objects = roles(key)
    live = objects[slot]
    objects[slot] = old
    group = [(n, objects.pop(n)) for n in (1, slot if packed else 20)]
    data = build_with_object_stream(
        objects, group, {n: i for i, (n, _) in enumerate(group)}, 1, deflate=True
    )
    number = 25
    if middle is not None:
        data = _replace(data, slot, middle, number, packed)
        number += 1 + int(packed)
    return _replace(data, slot, live, number, packed)


def element(key=b"Body#20text"):
    return b"<< /S /" + key + b" /P 24 0 R /Pg 3 0 R /K 1 >>"


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "old,key,decoded",
    [
        (b"#42ody#20text", b"Body#20text", "Body text"),
        (b"R#C3#B4le#20A", b"R#c3#b4le#20A", "Rôle A"),
        (b"R#c3#b4le", b"R#C3#B4le", "Rôle"),
        (b"A#23#20B", b"A#23#20B", "A# B"),
    ],
)
def test_only_the_latest_element_survives(packed, old, key, decoded):
    first = element(old)
    second = first.replace(b"/P 24", b"/Type /StructElem /C /Old /P 20")
    data = history(packed, first, key=key, middle=second)
    result = snapshot(data)
    assert result == snapshot(data)
    assert data == history(packed, first, key=key, middle=second)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        tree = copy.Root.StructTreeRoot
        assert bytes(tree.K.S) == b"/" + decoded.encode()
        assert tree.RoleMap["/" + decoded] == q.Name.P
        assert tree.K.P.objgen == tree.objgen and tree.K.K == 0 and "/C" not in tree.K
        assert tree.K.Pg.objgen == copy.pages[0].obj.objgen
        assert tree.ParentTree.Nums[1][0].objgen == tree.K.objgen
        assert copy.pages[0].Resources.XObject.PdfactsW0.read_bytes() == BLUE
        assert "/Prev" not in copy.trailer and "/AcroForm" not in copy.Root
        assert "/Annots" not in copy.pages[0].obj and not copy.get_warnings()


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "before,after",
    [
        (b"Body#20text", b"Body#20Text"),
        (b"Body#20text", b"Body#20#20text"),
        (b"Body#20text", b"Unused#20heading"),
        (b"Body#20text", b"#EF#BF#BD"),
        (b"Body#20text", b"#FF"),
        (b"/Pg 3 0 R", b"/Pg 2 0 R"),
        (b"/Pg 3 0 R", b""),
        (b"/P 24 0 R", b"/P 24"),
        (b"/P 24 0 R", b"/P 21 0 R"),
        (b"/K 1", b""),
        (b"/K 1", b"/K 1 /Type /Page"),
        (b"/K 1", b"/K 1 /FT /Tx"),
        (b"/K 1", b"/K 1 /S /Body#20text"),
        (b"/K 1", b"/K 1 /C /Body#20text"),
        (b"/K 1", b"/K 1 /A << /S /Body#20text >>"),
        (b"/K 1", b"/K 1 /A [<< /ByteRange [] >>]"),
        (b"/K 1", b"/K 1 /A << /Perms null >>"),
        (b"/K 1", b"/K 1 /A << /SigFlags 1 >>"),
        (b"/K 1", b"/K 1 /A << /Type /DocTimeStamp >>"),
        (b"/K 1", b"/K 1 /A << /Encrypt 9 0 R >>"),
    ],
)
def test_every_intermediate_save_is_checked(packed, before, after):
    with pytest.raises(p.FlattenFailedError):
        snapshot(history(packed, element(b"P"), middle=element().replace(before, after)))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("slot", [22, 23])
def test_role_context_does_not_spread_to_map_or_action(packed, slot):
    with pytest.raises(p.FlattenFailedError):
        snapshot(history(packed, element(), slot=slot))


@pytest.mark.parametrize("packed", [False, True])
def test_an_old_ordinary_ascii_name_does_not_need_to_match(packed):
    snapshot(history(packed, element(b"Span")))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "old,live",
    [
        (b"R#C3#B4le#GG", b"R#C3#B4le#23GG"),
        (b"#41" * 83 + b"#C3#B4", b"A" * 83 + b"#C3#B4"),
        (b"R#EF#BF#BD", b"R#EF#BF#BD"),
    ],
)
def test_old_utf8_role_requires_an_unambiguous_spelling(packed, old, live):
    with pytest.raises(p.FlattenFailedError):
        snapshot(history(packed, element(old), key=live))
