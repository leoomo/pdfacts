"""Synthetic tagged table cells. Spans are data, never inferred header scopes."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build
from test_flatten_static_blank import snapshot
from test_flatten_tagged import tagged
from test_gate_static_acceptance import gate
from test_static_logical_artifacts import encode


def table(dimensions=b"/RowSpan 2", section=b"TBody"):
    objects = tagged(branching=True)
    objects[21] = objects[21].replace(b"22 0 R", b"50 0 R")
    objects[50] = b"<< /S /Table /P 21 0 R /K 51 0 R >>"
    objects[51] = b"<< /S /TR /P 50 0 R /K [22 0 R] >>"
    if section:
        objects[50] = objects[50].replace(b"51 0 R", b"52 0 R")
        objects[51] = objects[51].replace(b"50 0 R", b"52 0 R")
        objects[52] = b"<< /S /" + section + b" /P 50 0 R /K [51 0 R] >>"
    objects[22] = b"<< /S /TD /P 51 0 R /Pg 3 0 R /K 1 /A << /O /Table " + dimensions + b" >> >>"
    return objects


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("section", [None, b"TBody", b"THead", b"TFoot"])
@pytest.mark.parametrize(
    "dimensions,expected",
    [
        (b"/RowSpan 2", {"/RowSpan": 2}),
        (b"/ColSpan 4096", {"/ColSpan": 4096}),
        (b"/RowSpan 1 /ColSpan 3", {"/RowSpan": 1, "/ColSpan": 3}),
    ],
)
def test_preserve_spans_without_adding_a_scope(packed, section, dimensions, expected):
    data = encode(table(dimensions, section), packed)
    result = snapshot(data)
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        tree = doc.Root.StructTreeRoot
        table_node = tree.K.K[2]
        row = table_node.K.K[0] if section else table_node.K
        cell = row.K[0]
        assert table_node.S == q.Name.Table and row.S == q.Name.TR and cell.S == q.Name.TD
        assert cell.objgen == tree.ParentTree.Nums[1][1].objgen
        assert cell.P.objgen == row.objgen and cell.K == 1
        assert not cell.A.is_indirect and dict(cell.A.items()) == {"/O": q.Name.Table, **expected}
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "dimensions",
    [
        b"",
        b"/RowSpan 0",
        b"/ColSpan -1",
        b"/RowSpan 4097",
        b"/ColSpan 1.5",
        b"/ColSpan true",
        b"/RowSpan 2 /ColSpan 0",
        b"/RowSpan 00000000002",
        b"/RowSpan 2 /Scope /Other",
        b"/RowSpan 2 /Summary (extra)",
        b"/RowSpan 2 /Next << >>",
        b"/RowSpan 2 /S /JavaScript",
        b"/RowSpan 2 /RowSpan 2",
        b"/ColSpan 54 0 R",
    ],
)
def test_reject_ambiguous_values_and_extra_entries(dimensions):
    objects = table(dimensions)
    if b"54 0 R" in dimensions:
        objects[54] = b"2"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


@pytest.mark.parametrize(
    "ref,old,new",
    [
        (22, b"/TD", b"/TH"),
        (22, b"/TD", b"/P"),
        (51, b"/TR", b"/Div"),
        (50, b"/Table", b"/Sect"),
        (52, b"/TBody", b"/P"),
        (22, b"/P 51", b"/P 50"),
        (22, b"/O /Table", b"/O /Other"),
        (22, b"/A << /O /Table /RowSpan 2 >>", b"/A 54 0 R"),
        (22, b"/A << /O /Table /RowSpan 2 >>", b"/A [<< /O /Table /RowSpan 2 >>]"),
        *[
            (20, b"/Intro", b"/" + name + b" /Span /Intro")
            for name in (b"Table", b"TBody", b"TR", b"TD")
        ],
    ],
)
def test_refuse_wrong_roles_and_owners(ref, old, new):
    objects = table()
    assert old in objects[ref]
    if b"54 0 R" in new:
        objects[54] = b"<< /O /Table /RowSpan 2 >>"
    objects[ref] = objects[ref].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


def test_changed_valid_span_fails_reopen_and_independent_check(monkeypatch):
    data = build(table(), 1)
    result = snapshot(data)

    def alter(blob):
        assert blob.count(b"/RowSpan 2") == 1
        return blob.replace(b"/RowSpan 2", b"/RowSpan 3")

    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(result, data=alter(result.data)))
    write = QpdfDocument.write_flattened
    changed = False

    def tamper(*args):
        nonlocal changed
        answer = write(*args)
        changed = True
        return replace(answer, data=alter(answer.data))

    monkeypatch.setattr(QpdfDocument, "write_flattened", tamper)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    assert changed


def test_all_modes_keep_their_own_table_and_page_slots(tmp_path, monkeypatch):
    from test_gate_static_acceptance import end_to_end, sha

    data = build(table(), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"table": data})
    assert status == 0 and receipt["full acceptance"]
    modes = receipt["inputs"][sha(data)]["modes"]
    assert all(modes[mode]["outcome"] == "success" for mode in gate.MODES)
    assert receipt["default strict identical"]
    visual = receipt["visuals"][modes["static"]["visual"]]
    for view in ("scales", "print scales"):
        for scale in gate.SCALES:
            row = visual[view][str(scale)]
            assert row["pages"] == 2 and row["changed"] == 0


@pytest.mark.parametrize("role", [b"TD", b"TR", b"TBody", b"Table"])
def test_indirect_role_does_not_authorize_an_unscoped_span(role):
    objects = table()
    ref = {b"TD": 22, b"TR": 51, b"TBody": 52, b"Table": 50}[role]
    objects[ref] = objects[ref].replace(b"/S /" + role, b"/S 54 0 R")
    objects[54] = b"/" + role
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


def test_root_is_not_the_table_even_if_it_supplies_the_name():
    objects = table(section=None)
    objects[20] = objects[20].replace(b"/K 21", b"/S /Table /K 21")
    objects[21] = objects[21].replace(b"50 0 R", b"22 0 R").replace(b"/Document", b"/TR")
    objects[22] = objects[22].replace(b"/P 51", b"/P 21")
    del objects[50], objects[51]
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


def test_header_with_an_explicit_scope_keeps_existing_support():
    objects = table(b"/Scope /Row /ColSpan 2")
    objects[22] = objects[22].replace(b"/TD", b"/TH")
    result = snapshot(build(objects, 1))
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        owner = doc.Root.StructTreeRoot.ParentTree.Nums[1][1]
        assert owner.S == q.Name.TH and owner.A.Scope == q.Name.Row and owner.A.ColSpan == 2
