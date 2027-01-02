"""Synthetic page ranges indexed from zero."""

import pytest

import pdfacts as p
from synthetic.builder import build


def labels(tree=None, *, count=7, extra=None):
    catalog = b"/PageLabels 3 0 R" if tree is not None else b""
    pages = range(10, 10 + count)
    refs = b" ".join(b"%d 0 R" % n for n in pages)
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R " + catalog + b" >>",
        2: b"<< /Type /Pages /Count %d /Kids [%s] /MediaBox [0 0 100 200] >>" % (count, refs),
        **{n: b"<< /Type /Page /Parent 2 0 R >>" for n in pages},
        **(extra or {}),
    }
    if tree is not None:
        objects[3] = tree
    with p.open(build(objects, 1)) as doc:
        return p.page_labels(doc)


def test_ranges():
    assert labels(b"<< /Nums [0 << /S /r >> 3 << /S /D >> 5 << /P (A-) /S /D >>] >>") == (
        "i",
        "ii",
        "iii",
        "1",
        "2",
        "A-1",
        "A-2",
    )


def test_children():
    assert labels(
        b"<< /Kids [4 0 R 5 0 R] >>",
        extra={
            4: b"<< /Limits [0 0] /Nums [0 << /S /D /St 5 >>] >>",
            5: b"<< /Limits [2 2] /Nums [2 << /S /a /St 25 >>] >>",
        },
    ) == ("5", "6", "y", "z", "aa", "bb", "cc")


@pytest.mark.parametrize(
    "spec,want",
    [
        (b"/P (appendix)", ("appendix", "appendix")),
        (b"/S /R /St 3998", ("MMMCMXCVIII", "MMMCMXCIX")),
        (b"/S /A /St 52", ("ZZ", "AAA")),
    ],
)
def test_styles(spec, want):
    assert labels(b"<< /Nums [0 << " + spec + b" >>] >>", count=2) == want


@pytest.mark.parametrize(
    "tree",
    [
        b"/Nums [1 << /S /D >>]",
        b"/Nums [0 << >> 3 << >> 2 << >>]",
        b"/Kids [3 0 R]",
        b"/Nums [0 << >> 0 << >>]",
        b"/Nums [0 << >> 7 << >>]",
        b"/Nums []",
    ],
)
def test_invalid_tree(tree):
    assert labels(b"<< " + tree + b" >>").reason is p.UnknownReason.INVALID


def test_absent():
    assert labels() is None


@pytest.mark.parametrize(
    "spec", [b"/St 0 /S /D", b"/S /Q", b"/S /A /St 999999999", b"/S /R /St 4000"]
)
def test_invalid_range(spec):
    first, second = labels(b"<< /Nums [0 << " + spec + b" >> 1 << /S /D >>] >>", count=2)
    assert isinstance(first, p.Unknown) and second == "1"


def test_limits_must_describe_the_actual_keys():
    result = labels(b"<< /Kids [4 0 R] >>", extra={4: b"<< /Limits [0 1] /Nums [0 << /S /D >>] >>"})
    assert result.reason is p.UnknownReason.INVALID


def test_number_tree_depth():
    extra = {i: b"<< /Kids [%d 0 R] >>" % (i + 1) for i in range(20, 84)}
    extra[84] = b"<< /Nums [0 << /S /D >>] >>"
    result = labels(b"<< /Kids [20 0 R] >>", extra=extra)
    assert result.reason is p.UnknownReason.INVALID
    assert "depth" in result.detail


@pytest.mark.parametrize(
    "tree,extra",
    [
        (b"<< /Kids [4 0 R] >>", {4: b"<< /Nums [0 << /S /D >>] >>"}),
        (b"<< /Kids [<< /Limits [0 0] /Nums [0 << /S /D >>] >>] >>", {}),
    ],
)
def test_invalid_node_shape(tree, extra):
    assert labels(tree, count=2, extra=extra).reason is p.UnknownReason.INVALID


def test_wrong_label_type_only_invalidates_its_range():
    a, b, c = labels(
        b"<< /Nums [0 << /Type /Pages /S /D >> 2 << /Type /PageLabel /S /D >>] >>", count=3
    )
    assert a.reason is b.reason is p.UnknownReason.INVALID
    assert c == "1"


def test_matching_root_leaf_bounds():
    assert labels(b"<< /Limits [0 0] /Nums [0 << /S /D >>] >>", count=2) == ("1", "2")


@pytest.mark.parametrize("bounds", [b"0 2", b"1 2", b"0 3"])
def test_number_tree_root_bounds(bounds):
    result = labels(
        b"<< /Limits [" + bounds + b"] /Kids [4 0 R 5 0 R] >>",
        count=4,
        extra={
            4: b"<< /Limits [0 0] /Nums [0 << /S /D >>] >>",
            5: b"<< /Limits [2 2] /Nums [2 << /S /a >>] >>",
        },
    )
    if bounds == b"0 2":
        assert result == ("1", "2", "a", "b")
    else:
        assert result.reason is p.UnknownReason.INVALID
