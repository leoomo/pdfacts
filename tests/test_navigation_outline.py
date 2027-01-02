"""Synthetic two-level bookmark trees with known references."""

import pytest

import pdfacts as p
from synthetic.builder import build


def read(tree, root=b"/Outlines 5 0 R"):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /Dests << /start [3 0 R /Fit] >> " + root + b" >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 100 200] >>",
            3: b"<< /Type /Page /Parent 2 0 R >>",
            **tree,
        },
        1,
    )
    with p.open(data) as doc:
        return p.outline(doc)


TREE = {
    5: b"<< /First 6 0 R /Last 8 0 R >>",
    6: b"<< /Title (A\\200) /Parent 5 0 R /First 7 0 R /Last 7 0 R "
    b"/Count 1 /Next 8 0 R /Dest /start >>",
    7: b"<< /Title <FEFF4E2D> /Parent 6 0 R /Dest [3 0 R /Fit] >>",
    8: b"<< /Title (B) /Parent 5 0 R /Prev 6 0 R /First 9 0 R /Last 9 0 R /Count -1 >>",
    9: b"<< /Title (C) /Parent 8 0 R /A << /S /URI /URI (https://example.invalid/) >> >>",
}


def test_preorder():
    items = read(TREE)
    assert [(i.index, i.parent, i.depth, i.title, i.open, i.ref.object_number) for i in items] == [
        (0, None, 0, "A•", True, 6),
        (1, 0, 1, "中", None, 7),
        (2, None, 0, "B", False, 8),
        (3, 2, 1, "C", None, 9),
    ]
    assert items[0].target.page_index == items[1].target.page_index == 0
    assert items[2].target is None
    assert items[3].target.uri == "https://example.invalid/"


def test_empty():
    assert read({}, b"") == read({5: b"<< >>"}) == ()


def test_conflict_local():
    items = read({**TREE, 7: TREE[7].replace(b"/Dest", b"/A << /S /Launch >> /Dest")})
    assert items[1].target.reason is p.UnknownReason.INVALID
    assert items[0].target.page_index == 0


@pytest.mark.parametrize(
    "number,before,after",
    [
        (8, b"/Prev", b"/Next 6 0 R /Prev"),
        (8, b"9 0 R", b"7 0 R"),
        (5, b"/Last 8", b"/Last 6"),
        (7, b"/Parent 6", b"/Parent 5"),
        (8, b"/Prev 6", b"/Prev 7"),
    ],
)
def test_bad_structure(number, before, after):
    assert (
        read({**TREE, number: TREE[number].replace(before, after)}).reason
        is p.UnknownReason.INVALID
    )


def test_depth():
    tree = {5: b"<< /First 6 0 R /Last 6 0 R >>"}
    for i in range(6, 72):
        child = b"/First %d 0 R /Last %d 0 R" % (i + 1, i + 1) if i < 71 else b""
        tree[i] = b"<< /Parent %d 0 R /Title (A) %s >>" % (i - 1, child)
    assert read(tree).reason is p.UnknownReason.INVALID


def test_bad_destination_bounds_leave_the_other_bookmark_readable():
    tree = {
        **TREE,
        6: TREE[6].replace(b"/Dest /start", b"/Dest (key)"),
        10: b"<< /Limits [(zzz) (zzz)] /Names [(key) [3 0 R /Fit]] >>",
    }
    items = read(tree, b"/Outlines 5 0 R /Names << /Dests << /Kids [10 0 R] >> >>")
    assert items[0].target.written == b"key"
    assert items[0].target.page_index.reason is p.UnknownReason.INVALID
    assert items[1].target.page_index == 0


def test_non_ascii_uri_keeps_the_action_kind():
    items = read({**TREE, 9: TREE[9].replace(b"(https://example.invalid/)", b"<7880>")})
    assert items[3].target.kind.raw == b"URI"
    assert items[3].target.uri.reason is p.UnknownReason.INVALID


def test_bookmark_matching_root_limits():
    tree = {**TREE, 6: TREE[6].replace(b"/Dest /start", b"/Dest (key)")}
    items = read(
        tree,
        b"/Outlines 5 0 R /Names << /Dests << /Limits [(key) (key)] "
        b"/Names [(key) [3 0 R /Fit]] >> >>",
    )
    assert items[0].target.page_index == 0
