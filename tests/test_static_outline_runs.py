"""Synthetic obsolete bookmark runs. No action is followed or executed."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build
from test_flatten_static_blank import snapshot
from test_static_navigation import navigation
from test_static_passive_indexes import packed


def runs():
    # A and C are still neighbours. One old path held X and Y, another
    # held Z. Only the obsolete entries remember either intermediate path.
    o = navigation()
    o.update(
        {
            40: b"<< /Parent 24 0 R /Title (old X) /Prev 25 0 R /Next 42 0 R /A 41 0 R >>",
            41: b"<< /S /GoTo /D (first) >>",
            42: b"<< /Parent 24 0 R /Title (old Y) /Prev 40 0 R /Next 27 0 R /A 43 0 R "
            b"/First 44 0 R /Last 44 0 R /Count -1 >>",
            43: b"<< /S /GoTo /D [16 0 R /Fit] >>",
            44: b"<< /Parent 42 0 R /Title (old child) /A 45 0 R >>",
            45: b"<< /S /GoTo /D (last) >>",
            50: b"<< /Parent 24 0 R /Title (old Z) /Prev 25 0 R /Next 27 0 R /A 51 0 R >>",
            51: b"<< /S /GoTo /D [3 0 R /Fit] >>",
        }
    )
    return o


@pytest.mark.parametrize("pack", [False, True])
@pytest.mark.parametrize("single", [False, True])
def test_live_gap_keeps_both_endpoints_and_loses_only_unreachable_items(pack, single):
    o = runs()
    if single:
        for i in range(40, 46):
            del o[i]
        o[40] = o.pop(50)
    data = packed(o) if pack else build(o, 1)
    result = snapshot(data)
    assert result == snapshot(data)
    assert data == (packed(o) if pack else build(o, 1))
    loss = result.static_loss
    assert (loss.retained_bookmarks, loss.discarded_bookmarks) == (3, 1 if single else 4)
    assert loss.retained_links == 1 and len(result.removed_actions) == 3
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.Outlines
        assert tree.Count == 3
        assert tree.First.Next.objgen == tree.Last.objgen
        assert tree.Last.Prev.objgen == tree.First.objgen
        assert [bytes(x.Title) for x in (tree.First, tree.First.First, tree.Last)] == [
            b"A",
            b"B",
            b"C",
        ]
        assert bytes(tree.First.A.D) == b"last"
        assert tree.Last.A.D[0].objgen == doc.pages[0].obj.objgen
        assert not any(
            isinstance(v, q.Dictionary) and "/Title" in v and bytes(v.Title).startswith(b"old")
            for v in doc.objects
        )
        assert not doc.get_warnings()


def below():
    o = runs()
    o[24] = o[24].replace(b"/Count 3", b"/Count 2")
    o[25] = o[25].replace(b"/Last 26", b"/Last 55").replace(b"/Count 1", b"/Count -2")
    o[26] = o[26].replace(b"/Title", b"/Next 55 0 R /Title")
    o[55] = b"<< /Parent 25 0 R /Prev 26 0 R /Title (D) /Dest (last) >>"
    o[50] = b"<< /Parent 25 0 R /Title (old Z) /Prev 26 0 R /Next 55 0 R /A 51 0 R >>"
    return o


def test_independent_gaps_under_closed_and_open_parents():
    result = snapshot(build(below(), 1))
    loss = result.static_loss
    assert (loss.retained_bookmarks, loss.discarded_bookmarks) == (4, 4)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.Outlines
        assert tree.Count == 2 and tree.First.Count == -2
        assert bytes(tree.First.First.Next.Title) == b"D"
        assert tree.First.Last.Prev.objgen == tree.First.First.objgen


@pytest.mark.parametrize(
    "n,old,new",
    [
        (40, b"/Prev 25 0 R", b""),
        (40, b"/Prev 25 0 R", b"/Prev null"),
        (40, b"/Prev 25", b"/Prev 26"),
        (40, b"/Prev 25", b"/Prev 27"),
        (40, b"/Prev 25", b"/Prev 42"),
        (40, b"/Prev 25", b"/Prev 44"),
        (40, b"/Prev 25", b"/Prev 24"),
        (40, b"/Next 42", b"/Next 50"),
        (40, b"/Next 42", b"/Next 40"),
        (42, b"/Prev 40", b"/Prev 50"),
        (42, b"/Next 27 0 R", b""),
        (42, b"/Next 27 0 R", b"/Next null"),
        (42, b"/Next 27", b"/Next 25"),
        (42, b"/Next 27", b"/Next 26"),
        (42, b"/Next 27", b"/Next 40"),
        (42, b"/Next 27", b"/Next 50"),
        (42, b"/Parent 24", b"/Parent 25"),
        (42, b"/Count -1", b"/Count -2"),
        (50, b"/Parent 24", b"/Parent 25"),
        (50, b"/A 51 0 R", b"/Dest (last)"),
        (50, b"/A 51", b"/A 41"),
        (50, b"/A 51", b"/A 29"),
        (51, b"/GoTo", b"/GoToR"),
        (51, b"/GoTo", b"/GoTo /Next 43 0 R"),
        (41, b"(first)", b"(missing)"),
        (25, b"/Next 27", b"/Next 40"),
        (27, b"/Prev 25", b"/Prev 42"),
        (1, b"/Pages", b"/Other 50 0 R /Pages"),
        (1, b"/Pages", b"/Other 43 0 R /Pages"),
        (1, b"/Pages", b"/Other 27 0 R /Pages"),
    ],
)
def test_incomplete_or_unaccounted_run_is_refused(n, old, new):
    o = runs()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_two_live_items_must_still_be_adjacent():
    o = runs()
    o[24] = o[24].replace(b"/Count 3", b"/Count 4")
    o[25] = o[25].replace(b"/Next 27", b"/Next 55")
    o[27] = o[27].replace(b"/Prev 25", b"/Prev 55")
    o[55] = b"<< /Parent 24 0 R /Prev 25 0 R /Next 27 0 R /Title (middle) /Dest (last) >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_a_previous_run_cannot_anchor_another():
    o = runs()
    o[50] = o[50].replace(b"/Prev 25", b"/Prev 40").replace(b"/Next 27", b"/Next 42")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_saved_live_edges_are_checked(monkeypatch):
    save = QpdfDocument.write_flattened

    def changed(*args):
        result = save(*args)
        with q.open(io.BytesIO(result.data)) as doc:
            tree = doc.Root.Outlines
            tree.First.A.D = q.String("first")
            dst = io.BytesIO()
            doc.save(dst, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            return replace(result, data=dst.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        snapshot(build(runs(), 1))
