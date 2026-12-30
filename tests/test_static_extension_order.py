"""Synthetic object stream graphs in one or more saves (#470)."""

import io
import struct

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build_with_object_stream, stream
from test_flatten_static import BLUE, BOX, FIRST, SECOND
from test_flatten_static_blank import PAPER, objects, sections, snapshot
from test_static_revisions import GREEN, changed, direct_update, update


def container(member, value, target=None):
    header = b"%d 0 " % member
    entries = b"/Type /ObjStm /N 1 /First %d" % len(header)
    if target is not None:
        entries += b" /Extends " + (b"%d 0 R" % target if isinstance(target, int) else target)
    return stream(header + value, entries)


def graph(edges, *, extra=None, split=False, tail=0):
    """Streams 13, 14 and 15 precede 7 in storage. Each owns its own slots."""
    items = objects()
    items[16] = stream(GREEN, BOX)
    members = {13: 10, 14: 11, 15: 12}
    for i in range(tail):
        members[20 + i] = 20 + tail + i
        items[20 + tail + i] = b"<< >>"
    for number, member in members.items():
        items[number] = container(member, items.pop(member), edges.get(number))
    if extra:
        items.update(extra)
    base = [(n, items.pop(n)) for n in (1, 5, 6)]
    indices = {n: i for i, (n, _) in enumerate(base)}
    indices.update(dict.fromkeys(members.values(), 0))
    data = build_with_object_stream(items, base, indices, 1, deflate=True)
    data = index_members(data, members)
    return sections(data, split=True) if split else data


def index_members(data, members):
    # The builder indexes 7. Give each additional stream its own type-2 row.
    xref = data.index(b"8 0 obj\n<< /Type /XRef")
    start = data.index(b"stream\n", xref) + 7
    rows = bytearray(data)
    for number, member in members.items():
        struct.pack_into(">BIH", rows, start + 7 * member, 2, number, 0)
    return bytes(rows)


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("edges", [{13: 7}, {13: 14, 14: 7, 15: 14}, {13: 15, 15: 14, 14: 7}])
def test_same_save_order_and_convergence_preserve_placements(edges, split):
    data = graph(edges, split=split)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.warnings == result.generated_appearances == ()
    assert result.static_loss.blank_widgets == 1
    assert result.removed_actions == (
        p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),
        p.RemovedAction(widget=FIRST, event="F", kind="JavaScript"),
        p.RemovedAction(widget=SECOND, event="F", kind="JavaScript"),
    )
    with p.open(result.data) as doc:
        assert doc.page_count == 1 and not doc.warnings
        assert p.fields(doc) == p.widgets(doc, 0) == ()
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0]
        assert "/AcroForm" not in doc.Root and "/Annots" not in page.obj
        assert page.Contents[1].read_bytes() == PAPER
        assert page.Contents[-1].read_bytes() == b"\nn Q\nq 1 0 0 1 10 10 cm /PdfactsW0 Do Q\n"
        assert page.Resources.XObject.PdfactsW0.read_bytes() == BLUE
        assert not doc.get_warnings()


@pytest.mark.parametrize("edges", [{13: 7}, {14: 13}])
def test_ordinary_modes_still_refuse_field_events(edges):
    data = graph(edges)
    for op in (p.FlattenForms(), p.FlattenForms(mode="strict"), p.FlattenForms(mode="compatible")):
        with pytest.raises(p.FlattenFailedError, match="field /AA entry"):
            p.EditSession(data).add(op).apply()


@pytest.mark.parametrize(
    "edges",
    [
        {13: 13},
        {13: 14, 14: 13},
        {13: 14, 14: 15, 15: 13},
        {13: 7, 14: 15, 15: 14},  # Separate cycle beside a valid path.
        {13: 14, 14: 15, 15: 14},  # A tail entering the cycle.
    ],
)
def test_all_components_must_be_acyclic(edges):
    with pytest.raises(p.FlattenFailedError, match="object stream extension"):
        snapshot(graph(edges))


def test_long_chain_uses_no_python_recursion():
    edges = {n: n + 1 for n in range(20, 1120)}
    assert snapshot(graph(edges, tail=1101)).static_loss.fields == 2
    edges[1120] = 20
    with pytest.raises(p.FlattenFailedError, match="object stream extension"):
        snapshot(graph(edges, tail=1101))


@pytest.mark.parametrize("target", [5, 8, 16, 99, b"14 1 R", b"null"])
def test_forward_target_needs_a_matching_active_container(target):
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(graph({13: target}))


def test_target_cannot_borrow_a_slot_or_have_an_unaccounted_alias():
    with pytest.raises(p.FlattenFailedError):
        snapshot(graph({13: 16}, extra={16: container(11, objects()[11])}))
    with pytest.raises(p.FlattenFailedError, match="shared static object"):
        snapshot(graph({13: 14, 15: 14}, extra={16: b"<< /Alias 14 0 R >>"}))


def test_later_save_cannot_supply_a_target_or_replace_a_container():
    with pytest.raises(p.FlattenFailedError, match="object stream extension"):
        snapshot(update(graph({14: 18}), changed()))
    with pytest.raises(p.FlattenFailedError):
        snapshot(direct_update(graph({13: 14}), 14, container(11, objects()[11])))


def test_later_save_can_extend_a_verified_earlier_chain():
    data = update(graph({13: 14, 14: 7}, split=True), changed(), extends=13)
    result = snapshot(data)
    assert result.removed_actions == (
        p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),
        p.RemovedAction(widget=SECOND, event="F", kind="JavaScript"),
    )
    with q.open(io.BytesIO(result.data)) as doc:
        assert doc.pages[0].Resources.XObject.PdfactsW0.read_bytes() == GREEN


def second_save(data, *, extends):
    """Two fresh containers plus unchanged rows for stream 14 and its slot 11."""
    prev = int(data.rsplit(b"startxref", 1)[1].split()[0])
    body = bytearray(data)
    rows = {5: (2, 18), 6: (2, 19), 11: (2, 14), 14: (1, data.index(b"14 0 obj\n"))}
    for number, slot, value, parent in ((18, 5, changed(), extends), (19, 6, objects()[6], 14)):
        rows[number] = (1, len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, container(slot, value, parent))
    rows[20] = (1, len(body))
    records = b"".join(struct.pack(">BIH", kind, value, 0) for kind, value in rows.values())
    xref = stream(
        records,
        b"/Type /XRef /Size 21 /Root 1 0 R /Prev %d /Index [5 2 11 1 14 1 18 3] /W [1 4 2]" % prev,
    )
    return bytes(body) + b"20 0 obj\n%s\nendobj\nstartxref\n%d\n%%%%EOF\n" % (xref, len(body))


def test_same_save_order_also_applies_to_updates():
    data = second_save(graph({}), extends=19)
    assert snapshot(data).removed_actions == (
        p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),
        p.RemovedAction(widget=SECOND, event="F", kind="JavaScript"),
    )


def test_repeated_rows_do_not_move_a_stream_into_the_later_save():
    # 14 still belongs to the first save. Its reference to the later 18
    # cannot be legitimised by listing both old rows in the new section.
    with pytest.raises(p.FlattenFailedError, match="object stream extension"):
        snapshot(second_save(graph({14: 18}), extends=None))


def test_late_container_cannot_claim_old_slots_even_with_a_backward_edge():
    # The current row for 11 resolves in 14, but the original save supplied
    # only a plain dictionary there. The extension points backwards to 13.
    data = graph({}, extra={14: b"<< >>"})
    replaced = direct_update(data, 14, container(11, objects()[11], 13))
    with pytest.raises(p.FlattenFailedError):
        snapshot(replaced)
