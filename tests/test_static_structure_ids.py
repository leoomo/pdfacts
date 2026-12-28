"""Synthetic structure identifiers, independent of destination names and object numbers."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream
from test_flatten_static_blank import snapshot
from test_static_structure_navigation import headings


def indexed():
    o = headings()
    o[20] = o[20].replace(b"/K ", b"/IDTree 40 0 R /K ")
    for n, key in [(21, b"<0080>"), (25, b"(A)"), (26, b"(heading)"), (27, b"<ff>")]:
        o[n] = o[n].replace(b"/S ", b"/ID " + key + b" /S ")
    o[40] = b"<< /Names [<0080> 21 0 R <41> 25 0 R (heading) 26 0 R <ff> 27 0 R] >>"
    return o


def encode(o, packed):
    if not packed:
        return build(o, 1)
    free = o.copy()
    members = [(n, free.pop(n)) for n in (1, 20, 21, 25, 26, 27, 40)]
    return build_with_object_stream(
        free, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("catalog", [False, True])
def test_ids_follow_siblings_and_marked_widgets_after_renumbering(packed, catalog):
    o = indexed()
    if catalog:
        o[1] = o[1].replace(b"/Pages", b"/Names 41 0 R /Pages")
        o[41] = b"<< /Dests 42 0 R >>"
        o[42] = b"<< /Names [(A) [3 0 R /Fit]] >>"
    data = encode(o, packed)
    result = snapshot(data)
    assert result == snapshot(data) and data == encode(o, packed)
    assert result.static_loss.retained_bookmarks == 2
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        first, second = tree.K
        left, right = first.K
        ids = tree.IDTree.Names
        assert tree.IDTree.objgen != (40, 0) and len(ids) == 8
        for i, (key, elem) in enumerate(
            zip([b"\x00\x80", b"A", b"heading", b"\xff"], [left, right, first, second], strict=True)
        ):
            assert bytes(ids[2 * i]) == key == bytes(elem.ID)
            assert ids[2 * i + 1].objgen == elem.objgen
        assert doc.Root.Outlines.First.SE.objgen == first.objgen
        assert doc.Root.Outlines.Last.SE.objgen == second.objgen
        assert [left.K[0].MCID, left.K[1], left.K[2].MCID, right.K.MCID] == [3, 0, 2, 1]
        assert "/AcroForm" not in doc.Root and "/Annots" not in doc.pages[0].obj
        if catalog:
            assert doc.Root.Names.Dests.Names[1][0].objgen == doc.pages[0].obj.objgen
        assert not doc.get_warnings()


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "number,old,new",
    [
        (40, b"<41>", b"(a)"),
        (40, b"<41>", b"<0080>"),
        (40, b"<41> 25 0 R", b""),
        (40, b"21 0 R", b"25 0 R"),
        (40, b"21 0 R", b"21 1 R"),
        (40, b"21 0 R", b"41 0 R"),
        (40, b"21 0 R", b"20 0 R"),
        (40, b"21 0 R", b"[21 0 R]"),
        (40, b"21 0 R", b""),
        (40, b"/Names", b"/Limits [<0080> <ff>] /Names"),
        (40, b"<41>", b"42 0 R"),
        (40, b"/Names", b"/Kids [41 0 R] /Names"),
        (20, b"/IDTree 40 0 R", b"/IDTree 40 1 R"),
        (20, b"/IDTree 40 0 R", b"/IDTree 40 0 R /IDTree 40 0 R"),
        (21, b"/ID <0080>", b""),
        (25, b"(A)", b"42 0 R"),
        (25, b"(A)", b"(heading)"),
        (25, b"(A)", b"null"),
        (25, b"(A)", b"/A"),
        (25, b"(A)", b"(A) /ID (A)"),
        (26, b"/S /H1", b"/Alias 40 0 R /S /H1"),
        (27, b"/S /H2", b"/Alias 26 0 R /S /H2"),
    ],
)
def test_ambiguous_pairs_and_owners_are_rejected(number, old, new, packed):
    o = indexed()
    o[41] = b"<< /S /Form /ID <0080> /P 20 0 R >>"
    o[42] = b"(A)"
    assert o[number].count(old) == 1
    o[number] = o[number].replace(old, new)
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(encode(o, packed))


@pytest.mark.parametrize(
    "change",
    [
        "shared",
        "unused",
        "stale",
        "indirect",
        "empty",
        "descending",
        "large",
        "missing",
        "named",
        "foreign",
    ],
)
def test_only_the_catalog_structure_can_own_an_exhaustive_direct_index(change):
    o = indexed()
    if change == "shared":
        o[41] = b"<< /Reference 40 0 R >>"
    elif change == "unused":
        o[41] = b"<< /Reference 21 0 R >>"
    elif change == "stale":
        o[20] = o[20].replace(b"/IDTree 40 0 R", b"")
        o[41] = b"<< /Type /StructTreeRoot /K 42 0 R /IDTree 40 0 R >>"
        o[42] = b"<< /P 41 0 R /S /Note /ID (old) >>"
        o[40] = b"<< /Names [(old) 42 0 R] >>"
    elif change == "indirect":
        o[41] = o[40].split(b"/Names ")[1].split(b" >>")[0]
        o[40] = b"<< /Names 41 0 R >>"
    elif change == "empty":
        o[40] = b"<< /Names [] >>"
    elif change == "descending":
        o[40] = o[40].replace(b"<0080> 21 0 R <41> 25 0 R", b"<41> 25 0 R <0080> 21 0 R")
    elif change == "large":
        for key in (25, 40):
            o[key] = o[key].replace(b"(A)" if key == 25 else b"<41>", b"(" + b"A" * 4097 + b")")
    elif change == "missing":
        o[25] = o[25].replace(b"/ID (A)", b"/ID ()")
        o[40] = o[40].replace(b"<41>", b"()")
    elif change == "named":
        o[28] = o[28].replace(b"[3 0 R /Fit] /SE 26 0 R", b"(A)")
    else:
        o[41] = b"<< /IDTree 42 0 R >>"
        o[42] = b"<< >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("change", ["remove", "move", "swap", "rename"])
def test_reopen_checks_the_exact_planned_ids(monkeypatch, change):
    write = QpdfDocument.write_flattened

    def changed(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data)) as doc:
            tree = doc.Root.StructTreeRoot
            pairs = tree.IDTree.Names
            if change == "remove":
                del tree["/IDTree"]
            elif change == "move":
                pairs[1] = pairs[3]
            elif change == "swap":
                left, right = tree.K[0].K
                left.ID, right.ID = right.ID, left.ID
                pairs[1], pairs[3] = right, left
            else:
                pairs[2] = q.String("B")
                pairs[3].ID = q.String("B")
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(
        p.FlattenFailedError,
        match="unverified static navigation" if change == "move" else "differ from plan",
    ):
        snapshot(build(indexed(), 1))


@pytest.mark.parametrize("packed", [False, True])
def test_one_live_index_with_two_bookmarks_and_unidentified_siblings(packed):
    o = headings()
    o[20] = o[20].replace(b"/K ", b"/IDTree 40 0 R /K ")
    o[26] = o[26].replace(b"/S /H1", b"/S /Note /ID (note)")
    o[29] = o[29].replace(b"/SE 27", b"/SE 26")
    o[40] = b"<< /Names [(note) 26 0 R] >>"
    result = snapshot(encode(o, packed))
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        note = doc.Root.StructTreeRoot.K[0]
        assert doc.Root.StructTreeRoot.IDTree.Names[1].objgen == note.objgen
        assert doc.Root.Outlines.First.SE.objgen == doc.Root.Outlines.Last.SE.objgen == note.objgen
        assert not doc.get_warnings()
    for value in (b"null", b"777 0 R", b"(note)", b"(other)"):
        changed = {**o, 27: o[27].replace(b"/S /H2", b"/S /H2 /ID " + value)}
        with pytest.raises(p.FlattenFailedError):
            snapshot(encode(changed, packed))


@pytest.mark.parametrize("packed", [False, True])
def test_structure_keys_share_the_destination_pair_limit(packed):
    o = indexed()
    o[1] = o[1].replace(b"/Pages", b"/Names 41 0 R /Pages")
    o[41] = b"<< /Dests 42 0 R >>"
    # The independent syntax cap is 4,096 array entries per leaf.
    # Split the 4,096 pairs across two leaves and add one structure key.
    pairs = b" ".join(b"(%04d) [3 0 R /Fit]" % n for n in range(2048))
    o[42] = b"<< /Names [" + pairs + b"] >>"

    def append(start, end):
        for i in range(start, end):
            o[i] = b"<< /S /Note /ID (n%04d) /P 20 0 R >>" % i
        refs = b" ".join(b"%d 0 R" % i for i in range(start, end))
        entries = b" ".join(b"(n%04d) %d 0 R" % (i, i) for i in range(start, end))
        o[20] = o[20].replace(b"27 0 R]", refs + b" 27 0 R]")
        o[40] = o[40].replace(b"<ff>", entries + b" <ff>")

    append(100, 2144)
    assert snapshot(encode(o, packed)).static_loss.retained_bookmarks == 2
    append(2144, 2145)
    with pytest.raises(p.FlattenFailedError, match="unverified static navigation"):
        snapshot(encode(o, packed))
