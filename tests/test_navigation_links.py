"""Synthetic navigation dictionaries. Page 0 is object 3 and page 1 is object 4."""

import pytest

import pdfacts as p
from synthetic.builder import build


def file_with(*targets, catalog=b"", rotation=0, extra=None):
    numbers = range(10, 10 + len(targets))
    refs = b" ".join(b"%d 0 R" % n for n in numbers)
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R " + catalog + b" >>",
        2: b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] /MediaBox [0 0 300 500] >>",
        3: b"<< /Type /Page /Parent 2 0 R /Rotate %d /Annots [5 0 R %s] >>" % (rotation, refs),
        4: b"<< /Type /Page /Parent 2 0 R >>",
        5: b"<< /Type /Annot /Subtype /Text /Rect [1 2 3 4] >>",
        **(extra or {}),
    }
    for n, target in zip(numbers, targets, strict=True):
        objects[n] = b"<< /Type /Annot /Subtype /Link /Rect [10 20 30 40] " + target + b" >>"
    return build(objects, 1)


def read(*targets, **kwargs):
    with p.open(file_with(*targets, **kwargs)) as doc:
        assert p.links(doc, 1) == ()
        return p.links(doc, 0)


@pytest.mark.parametrize("rotation", [0, 90])
def test_explicit_and_quads(rotation):
    link, other = read(
        b"/Dest [4 0 R /XYZ 100 200 null] /QuadPoints [10 40 30 40 10 20 30 20]",
        b"/Dest [3 0 R /Fit]",
        rotation=rotation,
    )
    assert link.ref == p.AnnotationRef(
        page_index=0, annotation_index=1, kind="Link", object_number=10, generation=0
    )
    assert other.ref.annotation_index == 2
    assert link.rect == p.Rect(10, 20, 30, 40)
    assert link.quads == (
        p.Quad(p.Point(10, 40), p.Point(30, 40), p.Point(10, 20), p.Point(30, 20)),
    )
    assert other.quads is None
    d = link.target
    assert isinstance(d, p.Destination)
    assert d.page_index == 1 and other.target.page_index == 0
    assert d.written[0] == p.ObjectRef(object_number=4, generation=0)
    assert d.written[1].raw == b"XYZ" and d.written[2:] == (100, 200, None)
    assert d.view == p.DestinationView(kind="XYZ", parameters=(100.0, 200.0, None))


@pytest.mark.parametrize(
    "view,args",
    [
        (b"Fit", ()),
        (b"FitB", ()),
        (b"FitH null", (None,)),
        (b"FitV 0", (0,)),
        (b"FitBH 2", (2,)),
        (b"FitBV 3", (3,)),
        (b"FitR 10 20 30 40", (10, 20, 30, 40)),
    ],
)
def test_views(view, args):
    (link,) = read(b"/Dest [4 0 R /" + view + b"]")
    assert link.target.view == p.DestinationView(kind=view.split()[0].decode(), parameters=args)


TREE = b"/Names << /Dests << /Kids [6 0 R] >> >>"
LEAF = b"<< /Limits [(key) (key)] /Names [(key) << /D [4 0 R /Fit] >>] >>"
LEGACY = b"/Dests << /key [4 0 R /Fit] >>"


@pytest.mark.parametrize(
    "name,catalog", [(b"(key)", TREE), (b"/key", LEGACY), (b"(key)", TREE + b" " + LEGACY)]
)
def test_named(name, catalog):
    link, action = read(
        b"/Dest " + name, b"/A << /S /GoTo /D " + name + b" >>", catalog=catalog, extra={6: LEAF}
    )
    assert link.target.page_index == 1
    assert link.target.view.kind == "Fit"
    assert link.target.written == b"key" if name == b"(key)" else link.target.written.raw == b"key"
    assert action.target.kind.raw == b"GoTo" and action.target.destination == link.target


@pytest.mark.parametrize(
    "catalog,leaf",
    [
        (b"", LEAF),
        (TREE + b" /Dests << /key [3 0 R /Fit] >>", LEAF),
        (TREE, b"<< /Kids [6 0 R] >>"),
        (TREE, b"<< /Names [(key) [3 0 R /Fit] (key) [4 0 R /Fit]] >>"),
        (TREE, b"<< /Kids [7 0 R 7 0 R] >>"),
    ],
)
def test_unresolved(catalog, leaf):
    (link,) = read(b"/Dest (key)", catalog=catalog, extra={6: leaf, 7: LEAF})
    assert link.target.written == b"key"
    assert isinstance(link.target.page_index, p.Unknown)
    assert isinstance(link.target.view, p.Unknown)


def test_inert_actions():
    uri, remote, script = read(
        b"/A << /S /URI /URI (https://example.invalid/) >>",
        b"/A << /S /GoToR /F (remote.pdf) /D [0 /Fit] >>",
        b"/A << /S /JavaScript /JS (unused) >>",
    )
    assert uri.target.kind.raw == b"URI"
    assert uri.target.uri == "https://example.invalid/" and uri.target.destination is None
    for link, kind in [(remote, b"GoToR"), (script, b"JavaScript")]:
        assert link.target.kind.raw == kind
        assert link.target.uri is None and link.target.destination is None


def test_invalid():
    both, bad = read(b"/Dest [4 0 R /Fit] /A << /S /URI /URI (unused) >>", b"/Dest [5 0 R /Fit]")
    assert both.target.reason is p.UnknownReason.INVALID
    assert isinstance(bad.target.page_index, p.Unknown)


def test_item_bound():
    with p.open(file_with(b"/Dest [4 0 R /Fit]"), limits=p.Limits(max_items_per_page=1)) as doc:
        with pytest.raises(p.LimitExceededError):
            p.links(doc, 0)
