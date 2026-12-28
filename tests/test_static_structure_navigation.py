"""Synthetic local outlines linked to logical elements. Never follow a target."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream
from test_flatten_static_blank import snapshot
from test_static_marked import linked
from test_static_pipeline import nested


def headings(widgets=True):
    """Two distinct headings on one page. Only the first has children."""
    o = linked() if widgets else nested()
    children = b"[21 0 R 25 0 R]" if widgets else b"21 0 R"
    o[20] = o[20].replace(b"/K " + children, b"/K [26 0 R 27 0 R]")
    for n in (21, 25) if widgets else (21,):
        o[n] = o[n].replace(b"/P 20 0 R", b"/P 26 0 R")
    o[26] = b"<< /S /H1 /Pg 3 0 R /P 20 0 R /K " + children + b" >>"
    o[27] = b"<< /S /H2 /Pg 3 0 R /P 20 0 R >>"
    o[24] = b"<< /Type /Outlines /First 28 0 R /Last 29 0 R /Count 2 >>"
    o[28] = b"<< /Parent 24 0 R /Title (A) /Next 29 0 R /Dest [3 0 R /Fit] /SE 26 0 R >>"
    o[29] = b"<< /Parent 24 0 R /Title (B) /Prev 28 0 R /Dest [3 0 R /FitH 20] /SE 27 0 R >>"
    return o


def encode(objects, packed):
    if not packed:
        return build(objects, 1)
    o = objects.copy()
    members = [(n, o.pop(n)) for n in (1, 20, 21, 24, 26, 27, 28, 29)]
    return build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("widgets", [False, True])
def test_outline_reaches_the_planned_structure(packed, widgets):
    data = encode(headings(widgets), packed)
    result = snapshot(data)
    assert snapshot(data) == result and data == encode(headings(widgets), packed)
    assert result.static_loss.retained_bookmarks == 2
    assert result.static_loss.discarded_bookmarks == 0
    assert result.static_loss.unlinked_widgets == (0 if widgets else 3)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        first, second = copy.Root.StructTreeRoot.K
        a, b = copy.Root.Outlines.First, copy.Root.Outlines.Last
        page = copy.pages[0].obj
        assert "/Annots" not in page and "/AcroForm" not in copy.Root
        assert (str(a.Title), str(b.Title)) == ("A", "B")
        assert a.Next.objgen == b.objgen and b.Prev.objgen == a.objgen
        assert a.SE.objgen == first.objgen != second.objgen == b.SE.objgen
        assert (
            a.Dest[0].objgen == a.SE.Pg.objgen == b.Dest[0].objgen == b.SE.Pg.objgen == page.objgen
        )
        assert first.S == q.Name.H1 and second.S == q.Name.H2
        if widgets:
            left, right = first.K
            assert left.K[0].MCID == 3 and left.K[1] == 0 and left.K[2].MCID == 2
            assert right.K.MCID == 1
        else:
            assert first.K.K == 0
        assert not copy.get_warnings()


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "target",
    [
        b"null",
        b"3 0 R",
        b"5 0 R",
        b"20 0 R",
        b"30 0 R",
        b"999 0 R",
        b"[26 0 R]",
        b"<< /S /H1 /Pg 3 0 R >>",
        b"26 0 R /SE 27 0 R",
    ],
)
def test_only_verified_logical_elements_can_be_targets(packed, target):
    o = headings()
    o[30] = b"<< /S /H1 /P 20 0 R /Pg 3 0 R >>"
    o[28] = o[28].replace(b"/SE 26 0 R", b"/SE " + target)
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(encode(o, packed))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("change", ["page", "missing", "action", "named", "detached", "untagged"])
def test_structure_destination_requires_explicit_same_page_and_live_owner(packed, change):
    o = headings()
    if change == "page":
        o[2] = o[2].replace(b"3 0 R]", b"3 0 R 30 0 R]").replace(b"/Count 1", b"/Count 2")
        o[30] = b"<< /Type /Page /Parent 2 0 R /StructParents 7 /Resources << >> >>"
        o[20] = o[20].replace(b"6 21 0 R]", b"6 21 0 R 7 []]")
        o[29] = o[29].replace(b"[3 0 R", b"[30 0 R")
    elif change == "missing":
        o[27] = o[27].replace(b"/Pg 3 0 R", b"")
    elif change == "action":
        o[30] = b"<< /S /GoTo /D [3 0 R /Fit] >>"
        o[29] = o[29].replace(b"/Dest [3 0 R /FitH 20]", b"/A 30 0 R")
    elif change == "named":
        o[1] = o[1].replace(b"/Pages", b"/Names 30 0 R /Pages")
        o[30] = b"<< /Dests 31 0 R >>"
        o[31] = b"<< /Names [(same) [3 0 R /Fit]] >>"
        o[29] = o[29].replace(b"[3 0 R /FitH 20]", b"(same)")
    elif change == "detached":
        o[30] = b"<< /Parent 24 0 R /Title (old) /A 31 0 R /SE 26 0 R >>"
        o[31] = b"<< /S /GoTo /D [3 0 R /Fit] >>"
    else:
        o[1] = (
            o[1]
            .replace(b"/StructTreeRoot 20 0 R", b"")
            .replace(b"/MarkInfo << /Marked true >>", b"")
        )
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, packed))


@pytest.mark.parametrize("change", ["swap", "remove"])
def test_saved_heading_identity_is_checked_even_on_the_same_page(monkeypatch, change):
    write = QpdfDocument.write_flattened

    def changed(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data)) as doc:
            item = doc.Root.Outlines.First
            if change == "swap":
                item.SE = doc.Root.StructTreeRoot.K[1]
            else:
                del item["/SE"]
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        snapshot(build(headings(), 1))


@pytest.mark.parametrize("packed", [False, True])
def test_parent_tree_membership_does_not_make_an_outline_target_logical(packed):
    from test_static_detached_marks import detached, source

    o = detached()
    o[1] = o[1].replace(b"/Pages", b"/Outlines 62 0 R /Pages")
    o[62] = b"<< /Type /Outlines /First 63 0 R /Last 63 0 R /Count 1 >>"
    o[63] = b"<< /Parent 62 0 R /Title (A) /Dest [3 0 R /Fit] /SE 22 0 R >>"
    assert snapshot(source(o, packed)).static_loss.retained_bookmarks == 1
    for target in [51, 54, 58]:
        changed = {**o, 63: o[63].replace(b"/SE 22", b"/SE %d" % target)}
        with pytest.raises(p.FlattenFailedError, match="unverified static navigation"):
            snapshot(source(changed, packed))
