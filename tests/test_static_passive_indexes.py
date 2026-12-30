"""Passive catalog and outline bindings in byte-built synthetic files."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_static import form
from test_flatten_static_blank import snapshot
from test_static_navigation import navigation

RED = b"q /Paint gs 1 0 0 rg 0 0 20 20 re f Q"
STATE = b"/Type /ExtGState /BM /Normal /AIS false /CA 1 /ca 0.6"
RES = b"/Resources << /ExtGState << /Paint << " + STATE + b" >> >> >>"
BOX = b"/Type /XObject /Subtype /Form /BBox [0 0 20 20]"


def indexes():
    o = navigation()
    o[21] = b"<< /AP 40 0 R /Dests 22 0 R >>"
    # "last" also names a local destination, "art" is only an appearance.
    o[40] = b"<< /Names [(art) 41 0 R (last) 42 0 R] >>"
    o[41] = stream(zlib.compress(RED), BOX + b" /Filter /FlateDecode " + RES)
    o[42] = stream(b"q Q", BOX + b" /Resources << >>")
    return o


def packed(o):
    free = o.copy()
    # The byte builder reserves 7 and 8 for its object and xref streams.
    for widget, old, new in ((5, 7, 47), (6, 8, 48)):
        free[new] = free.pop(old)
        free[widget] = free[widget].replace(b"/N %d " % old, b"/N %d " % new)
    members = [(n, free.pop(n)) for n in (1, 21, 22, 25, 28, 40)]
    return build_with_object_stream(
        free, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


def refused(o):
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(build(o, 1))


@pytest.mark.parametrize("compressed", [False, True])
def test_distinct_named_collections_survive_renumbering(compressed):
    o = indexes()
    data = packed(o) if compressed else build(o, 1)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.warnings == result.generated_appearances == ()
    assert len(result.removed_actions) == 3
    assert result.static_loss.retained_bookmarks == 3
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.Names
        assert bytes(doc.Root.Outlines.First.A.D) == bytes(tree.Dests.Names[2]) == b"last"
        assert tree.Dests.Names[3][0].objgen == doc.pages[1].obj.objgen
        first, red, second, empty = tree.AP.Names
        assert (bytes(first), bytes(second)) == (b"art", b"last")
        assert red.objgen != (41, 0) and red.objgen != empty.objgen
        assert red.read_bytes() == RED and red.read_raw_bytes() == zlib.compress(RED)
        assert red.Resources.ExtGState.Paint.BM == q.Name.Normal
        assert float(red.Resources.ExtGState.Paint.ca) == 0.6
        assert empty.read_bytes() == b"q Q"
        placed = doc.pages[0].Resources.XObject
        assert len(placed) == 2
        assert all(obj.objgen not in (red.objgen, empty.objgen) for obj in placed.values())
        assert not doc.get_warnings()


def test_appearance_index_never_authorizes_a_jump():
    o = indexes()
    o[21] = b"<< /AP 40 0 R >>"
    del o[22]
    refused(o)
    o[28] = b"<< /S /GoTo /D [16 0 R /Fit] >>"
    with q.open(io.BytesIO(snapshot(build(o, 1)).data)) as copy:
        assert set(copy.Root.Names.keys()) == {"/AP"}
        assert copy.Root.Names.AP.Names[1].read_bytes() == RED


@pytest.mark.parametrize(
    "key,old,new",
    [
        (21, b"/AP", b"/EmbeddedFiles"),
        (21, b"/AP", b"/JavaScript"),
        (21, b"/AP", b"/Other"),
        (21, b"/AP", b"/Kids null /AP"),
        (21, b"/AP 40", b"/AP 22"),
        (21, b"/AP 40 0 R", b"/AP 40 1 R"),
        (40, b"/Names", b"/Names [] /Na#6des"),
        (40, b"/Names", b"/Kids [] /Names"),
        (40, b"(last)", b"(art)"),
        (40, b"(last)", b"(aaa)"),
        (40, b"(art)", b"()"),
        (40, b"(art)", b"/art"),
        (40, b"(art)", b"(" + b"a" * 4097 + b")"),
        (40, b"(last) 42 0 R", b"(last)"),
        (40, b"42 0 R", b"41 0 R"),
        (40, b"42 0 R", b"null"),
        (40, b"42 0 R", b"42 1 R"),
        (40, b"42 0 R", b"7 0 R"),
        (40, b"42 0 R", b"28 0 R"),
        (40, b"42 0 R", b"[3 0 R /Fit]"),
        (41, b"/Form", b"/Image"),
        (41, b"/BBox", b"/Group << >> /BBox"),
        (41, b"/BBox", b"/Ref << >> /BBox"),
        (41, b"/Paint", b"/Different"),
        (41, b"/Normal", b"/Multiply"),
        (41, b"/AIS false", b"/AIS true"),
        (41, b"/AIS false", b"/AIS null"),
        (41, b"/ca 0.6", b"/ca 0.6 /#63a 0.6"),
        (41, b"/ca 0.6", b"/ca 1.1"),
        (41, b"0 0 20 20", b"0 0 0 20"),
        (41, b"/Resources", b"/Matrix [1 0 0 0 0 0] /Resources"),
        (41, b"/ExtGState <<", b"/Other null /ExtGState <<"),
        (41, b"/ExtGState <<", b"/ExtGState << /Unused << /SMask 42 0 R >>"),
        (28, b"(last)", b"(art)"),
        (28, b"/GoTo", b"/GoToR"),
        (28, b"/GoTo", b"/GoTo /Next 10 0 R"),
    ],
)
def test_unproven_name_or_drawing(key, old, new):
    o = indexes()
    assert old in o[key]
    o[key] = o[key].replace(old, new)
    refused(o)


@pytest.mark.parametrize("ref", [21, 40, 41, 42])
def test_even_an_unlisted_reference_prevents_exclusive_ownership(ref):
    refused({**indexes(), 46: b"<< /Other %d 0 R >>" % ref})


def test_combined_index_limit_and_appearance_work():
    o = indexes()
    # Each leaf separately fits. Together they would exceed 4,096 pairs.
    destinations = b" ".join(b"(%04d) [3 0 R /Fit]" % n for n in range(4094))
    o[22] = o[22].replace(b"(first)", destinations + b" (first)")
    refused(o)
    o = indexes()
    o[42] = stream(
        zlib.compress(b" " * (8 * 1024 * 1024 + 1)), BOX + b" /Filter /FlateDecode /Resources << >>"
    )
    refused(o)


@pytest.mark.parametrize("body", [b"q", b"/Unknown Do", b"/Bad gs", b"Q", b"q " * 65 + b"Q " * 65])
def test_unselected_streams_use_the_drawing_checks(body):
    refused({**indexes(), 42: stream(body, BOX + b" /Resources << >>")})


def styled():
    o = navigation()
    o[25] = o[25].replace(b"/Title", b"/C [0.25 0 1] /F 3 /Title")
    o[26] = o[26].replace(b"/Title", b"/C [0 0 0] /F 0 /Title")
    return o


def test_title_style_and_destination_are_independent():
    result = snapshot(build(styled(), 1))
    with q.open(io.BytesIO(result.data)) as doc:
        parent = doc.Root.Outlines.First
        assert tuple(map(float, parent.C)) == (0.25, 0, 1)
        assert parent.F == 3 and bytes(parent.Title) == b"A"
        assert bytes(parent.A.D) == b"last"
        assert parent.First.F == 0 and list(parent.First.C) == [0, 0, 0]
        assert parent.First.Dest[0].objgen == doc.pages[0].obj.objgen
        assert parent.Next.Prev.objgen == parent.objgen
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "value",
    [
        b"/C [-0.1 0 0]",
        b"/C [0 1 2]",
        b"/C [1 1]",
        b"/C [1 1 0 0]",
        b"/C [true 0 0]",
        b"/C null",
        b"/C 32 0 R",
        b"/C [0 0 33 0 R]",
        b"/F true",
        b"/F 4",
        b"/F -1",
        b"/F 0.0",
        b"/F null",
        b"/F 33 0 R",
        b"/F 1 /#46 1",
    ],
)
def test_ambiguous_style_is_not_a_passive_declaration(value):
    o = styled()
    o[25] = o[25].replace(b"/C [0.25 0 1] /F 3", value)
    refused({**o, 32: b"[0 0 0]", 33: b"1"})


def detached():
    o = navigation()
    # Obsolete sibling chain 35 -> 32 below a live bookmark. Only 26
    # belongs to its current child list. The old tail has one child.
    o[35] = b"<< /Parent 25 0 R /Next 32 0 R /Title (old A) /A 36 0 R >>"
    o[32] = (
        b"<< /Parent 25 0 R /Prev 35 0 R /Title (old B) /A 33 0 R"
        b" /Count 1 /First 37 0 R /Last 37 0 R >>"
    )
    o[37] = b"<< /Parent 32 0 R /Title (old C) /A 38 0 R >>"
    o[33] = b"<< /S /GoTo /D (first) >>"
    o[36] = b"<< /S /GoTo /D [16 0 R /Fit] >>"
    o[38] = b"<< /S /GoTo /D [3 0 R /Fit] >>"
    return o


def test_unreachable_siblings_are_counted_without_repairing_the_live_parent():
    result = snapshot(build(detached(), 1))
    assert result.static_loss.retained_bookmarks == 3
    assert result.static_loss.discarded_bookmarks == 3
    assert len(result.removed_actions) == 3
    with q.open(io.BytesIO(result.data)) as doc:
        first = doc.Root.Outlines.First
        assert first.Count == 1 and first.First.objgen == first.Last.objgen
        assert bytes(first.First.Title) == b"B"
        assert not any(
            isinstance(v, q.Dictionary) and "/Title" in v and bytes(v.Title).startswith(b"old")
            for v in doc.objects
        )
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "key,old,new",
    [
        (35, b"/Next 32", b"/Next 26"),
        (35, b"/Next 32 0 R", b"/Next null"),
        (35, b"/Title", b"/Last null /Title"),
        (35, b"/Title", b"/First null /Last null /Title"),
        (35, b"/Title", b"/Count null /Title"),
        (32, b"/Prev 35", b"/Prev 26"),
        (32, b"/Parent 25", b"/Parent 24"),
        (32, b"/Count 1", b"/Count 2"),
        (37, b"/Parent 32", b"/Parent 25"),
        (35, b"/A 36", b"/A 33"),
        (35, b"/A 36", b"/A 28"),
        (33, b"(first)", b"(lost)"),
        (33, b"/GoTo", b"/GoToR"),
        (33, b"/GoTo", b"/GoTo /Next 38 0 R"),
        (35, b"/Next", b"/Prev 32 0 R /Next"),
        (1, b"/Pages", b"/Other 37 0 R /Pages"),
    ],
)
def test_ambiguous_or_reachable_old_chains_stop_the_copy(key, old, new):
    o = detached()
    assert old in o[key]
    o[key] = o[key].replace(old, new)
    refused(o)


def test_cycles_and_shared_detached_chains_fail():
    o = detached()
    o[35] = o[35].replace(b"/Next", b"/Prev 32 0 R /Next")
    o[32] = o[32].replace(b"/Prev", b"/Next 35 0 R /Prev")
    refused(o)
    # A second head under the same live item leaves the list ambiguous.
    o = detached()
    o[39] = b"<< /Parent 25 0 R /Title (Other) /A 40 0 R >>"
    o[40] = b"<< /S /GoTo /D (first) >>"
    refused(o)
    for ref in (32, 33, 35, 36, 37, 38):
        refused({**detached(), 45: b"[%d 0 R]" % ref})


@pytest.mark.parametrize("change", ["colour", "flags", "index", "binding", "bytes", "state"])
def test_saved_catalog_must_match_the_actual_plan(monkeypatch, change):
    save = QpdfDocument.write_flattened

    def tamper(*args):
        result = save(*args)
        with q.open(io.BytesIO(result.data)) as doc:
            node = doc.Root.Outlines.First
            pairs = doc.Root.Names.AP.Names
            if change == "colour":
                node.C[0] = 1
            if change == "flags":
                node.F = 2
            if change == "index":
                pairs[0] = q.String("another")
            if change == "binding":
                pairs[1], pairs[3] = pairs[3], pairs[1]
            if change == "bytes":
                pairs[3].write(b"q 0 g Q")
            if change == "state":
                pairs[1].Resources.ExtGState.Paint.ca = 1
            output = io.BytesIO()
            doc.save(output, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
        return replace(result, data=output.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", tamper)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        snapshot(build({**indexes(), 25: styled()[25]}, 1))


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize(
    "entries,reason",
    [
        (b"/EmbeddedFiles 44 0 R", "embedded file index key"),
        (b"/Embedded#46iles null /Dests 22 0 R", "embedded file index key"),
        (b"/IDS 44 0 R", "web capture index key"),
        (b"/URLS null", "web capture index key"),
        (b"/URLS 44 0 R /IDS 44 0 R", "web capture index key"),
        (b"/IDS 44 0 R /EmbeddedFiles null", "embedded file index key"),
        (b"/JavaScript 44 0 R /Dests 22 0 R", "unsupported script index combination"),
        (b"/PrivateSentinel 44 0 R", "unsupported catalog name collection"),
        (b"/EmbeddedFilesSuffix null", "unsupported catalog name collection"),
        (b"", "empty catalog name dictionary"),
    ],
)
def test_name_index_refusal_reports_only_a_known_category(compressed, entries, reason):
    o = indexes()
    o[21] = b"<< " + entries + b" >>"
    # An invalid leaf must not be interpreted to diagnose the catalog key.
    o[44] = b"<< /Names [(private-key) (private-payload)] >>"
    data = packed(o) if compressed else build(o, 1)
    with pytest.raises(p.FlattenFailedError) as caught:
        snapshot(data)
    assert caught.value.detail == f"unverified static navigation ({reason})"
    assert "private" not in repr(caught.value).lower()


def test_catalog_key_diagnostic_never_overrides_an_earlier_failure():
    o = indexes()
    o[1] = o[1].replace(b"/Names", b"/Dests << >> /Names")
    o[21] = b"<< /EmbeddedFiles null >>"
    with pytest.raises(p.FlattenFailedError) as caught:
        snapshot(build(o, 1))
    assert caught.value.detail == "unverified static navigation"


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_name_index_details_remain_static_only(mode):
    o = form(False)
    o[1] = o[1].replace(b"/Pages", b"/Names 21 0 R /Pages")
    o[21] = b"<< /IDS 22 0 R >>"
    o[22] = b"<< /Names [(private-key) 23 0 R] >>"
    o[23] = b"<< >>"
    data = build(o, 1)
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    answer = p.EditSession(data).add(op).apply()
    assert answer.static_loss is None
    with q.open(io.BytesIO(answer.data)) as copy:
        assert bytes(copy.Root.Names.IDS.Names[0]) == b"private-key"
    with pytest.raises(p.FlattenFailedError, match="web capture index key"):
        snapshot(data)
