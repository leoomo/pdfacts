"""Navigation preserved across form snapshots. All inputs are byte-built and synthetic."""

import zlib

import pytest

from synthetic.builder import build, stream
from test_gate_static_acceptance import gate
from test_static_navigation import navigation
from test_static_passive_indexes import BOX, indexes, packed
from test_static_structure_navigation import encode, headings


def twins():
    """Two bookmarks and a third heading identical in role, page and child presence."""
    o = headings()
    o[20] = o[20].replace(b"27 0 R]", b"27 0 R 30 0 R]")
    o[30] = o[27]
    return o


@pytest.mark.parametrize("pack", [False, True])
def test_same_role_and_page_cannot_substitute_for_the_correct_heading(pack):
    o = twins()
    data = encode(o, pack)
    o[29] = o[29].replace(b"/SE 27", b"/SE 30")
    different = encode(o, pack)
    assert gate.outline_items(data) != gate.outline_items(different)
    assert gate.navigation_digest(data) != gate.navigation_digest(different)
    result = gate.run_mode(data, "static")
    assert result["outcome"] == "success" and result["verifications"] == []
    assert gate.navigation_digest(result["_data"]) == gate.navigation_digest(data)
    assert [item["se"]["path"] for item in gate.outline_items(result["_data"])] == [(0,), (1,)]


@pytest.mark.parametrize("change", ["detached", "duplicate", "direct", "no tree"])
def test_structure_target_must_have_one_logical_position(change):
    o = twins()
    if change == "detached":
        o[20] = o[20].replace(b"27 0 R ", b"")
    if change == "duplicate":
        o[20] = o[20].replace(b"30 0 R", b"27 0 R")
    if change == "direct":
        o[29] = o[29].replace(b"27 0 R", o[27])
    if change == "no tree":
        o[1] = o[1].replace(b"/StructTreeRoot 20 0 R", b"")
    with pytest.raises(gate.VerificationError, match="logical"):
        gate.navigation_digest(build(o, 1))


@pytest.mark.parametrize("pack", [False, True])
@pytest.mark.parametrize("compress", [False, True])
def test_indexed_stream_body_matters_even_without_a_page_call(pack, compress):
    def make(body):
        o = indexes()
        o[42] = stream(
            zlib.compress(body) if compress else body,
            BOX + b" /Resources << >>" + (b" /Filter /FlateDecode" if compress else b""),
        )
        return packed(o) if pack else build(o, 1)

    data = make(b"q 0 g Q")
    assert gate.navigation_digest(data) != gate.navigation_digest(make(b"q 1 g Q"))
    result = gate.run_mode(data, "static")
    assert result["outcome"] == "success" and result["verifications"] == []
    assert gate.navigation_digest(result["_data"]) == gate.navigation_digest(data)


def test_link_source_page_is_part_of_navigation_even_without_a_backlink():
    o = navigation()
    o[18] = o[18].replace(b"/P 3 0 R ", b"")
    data = build(o, 1)
    o[3] = o[3].replace(b"18 0 R ", b"")
    o[16] = o[16].replace(b"/Rotate", b"/Annots [18 0 R] /Rotate")
    assert gate.navigation_digest(data) != gate.navigation_digest(build(o, 1))


def test_repeated_references_across_entries_remain_distinguishable():
    o = navigation()
    o[1] = o[1].replace(b"/Pages", b"/OpenAction 28 0 R /Pages")
    shared = build(o, 1)
    o[31] = o[28]
    o[1] = o[1].replace(b"/OpenAction 28", b"/OpenAction 31")
    assert gate.navigation_digest(shared) != gate.navigation_digest(build(o, 1))


@pytest.mark.parametrize("pack", [False, True])
@pytest.mark.parametrize("change", ["stream", "heading", "role"])
def test_repeatable_but_changed_copy_fails_the_actual_reopen_check(monkeypatch, pack, change):
    import io
    from dataclasses import replace

    import pikepdf as q

    import pdfacts as p

    if change == "stream":
        data = packed(indexes()) if pack else build(indexes(), 1)
    else:
        data = encode(twins(), pack)

    apply = p.EditSession.apply

    def change_copy(self):
        result = apply(self)
        with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
            if change == "stream":
                doc.Root.Names.AP.Names[3].write(b"q 0 g Q")
            elif change == "heading":
                doc.Root.Outlines.Last.SE = doc.Root.StructTreeRoot.K[2]
            else:
                doc.Root.Outlines.Last.SE.S = q.Name.H3
            output = io.BytesIO()
            doc.save(
                output,
                compress_streams=False,
                stream_decode_level=q.StreamDecodeLevel.none,
                deterministic_id=True,
            )
        return replace(result, data=output.getvalue())

    monkeypatch.setattr(p.EditSession, "apply", change_copy)
    record = gate.run_mode(data, "static")
    assert record["outcome"] == "success"
    assert record["verifications"] == [
        "a bookmark or its /SE identity changed"
        if change == "role"
        else "the navigation of the copy differs from the input's"
    ]


@pytest.mark.parametrize("key", [b"First", b"Next"])
def test_outline_walk_refuses_cycles(key):
    o = navigation()
    o[25] = o[25].replace(
        b"/" + key + b" 2" + (b"6" if key == b"First" else b"7"), b"/" + key + b" 25"
    )
    with pytest.raises(gate.VerificationError, match="outline tree"):
        gate.navigation_digest(build(o, 1))


def test_nonstream_keys_in_nested_resource_dictionaries_are_not_bookmark_edges():
    o = indexes()
    o[42] = stream(b"q Q", BOX + b" /Resources << /Properties << /Length 44 0 R /SE 45 0 R >> >>")
    o[44] = b"<< /Kind /One >>"
    o[45] = b"<< /Kind /Two >>"
    before = gate.navigation_digest(build(o, 1))
    for n in (44, 45):
        changed = build({**o, n: b"<< /Kind /Changed >>"}, 1)
        assert before != gate.navigation_digest(changed)
