"""Synthetic full and incremental xref streams for static copies (#392)."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import stream
from test_flatten_forms import _pixel
from test_flatten_static import BOX, FIRST, SECOND
from test_flatten_static_blank import objects, packed, sections, snapshot

GREEN = b"0 1 0 rg 0 0 20 20 re f"


def update(data, field, number=18, *, width=1, extends=None, trailer=b"", prev=None):
    """Replace field 5 in a fresh object stream, with a sparse xref update."""
    if prev is None:
        prev = int(data.rsplit(b"startxref", 1)[1].split()[0])
    extra = b"" if extends is None else b" /Extends %d 0 R" % extends
    group = stream(b"5 0 " + field, b"/Type /ObjStm /N 1 /First 4" + extra)
    base = data + b"%d 0 obj\n%s\nendobj\n" % (number, group)
    rows = b"".join(
        bytes([kind]) + offset.to_bytes(4, "big") + bytes(width)
        for kind, offset in [(2, number), (1, len(data)), (1, len(base))]
    )
    xref = stream(
        rows,
        b"/Type /XRef /Size %d /Root 1 0 R /Prev %d /Index [5 1 %d 2] /W [1 4 %d] "
        % (number + 2, prev, number, width)
        + trailer,
    )
    return base + b"%d 0 obj\n%s\nendobj\nstartxref\n%d\n%%%%EOF\n" % (number + 1, xref, len(base))


def changed():
    return objects()[5].replace(b"/F 11 0 R", b"").replace(b"/N 17", b"/N 16")


def initial():
    return packed({**objects(), 16: stream(GREEN, BOX)})


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("width", [0, 1, 2])
@pytest.mark.parametrize("extends", [None, 7])
def test_newest_widget_owns_art_and_actions(split, width, extends):
    source = sections(initial(), split=True) if split else initial()
    data = update(source, changed(), width=width, extends=extends)
    result = snapshot(data)
    assert result == snapshot(data)
    assert data == update(source, changed(), width=width, extends=extends)
    assert result.removed_actions == (
        p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),
        p.RemovedAction(widget=SECOND, event="F", kind="JavaScript"),
    )
    with p.open(result.data) as doc:
        assert not doc.warnings and p.fields(doc) == p.widgets(doc, 0) == ()
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 20, 20) == (0, 255, 0)
    with q.open(io.BytesIO(result.data)) as doc:
        assert "/Prev" not in doc.trailer and "/AcroForm" not in doc.Root
        assert all(e.type != 2 for e in doc.get_xref_table().values())
        assert [s.read_bytes() for s in doc.pages[0].Resources.XObject.values()] == [GREEN]


def test_two_updates_of_one_slot_preserve_only_the_last_binding():
    first = update(initial(), changed(), extends=7)
    last = update(first, objects()[5], 20, extends=18)
    result = snapshot(last)
    assert len(result.removed_actions) == 3
    with p.open(result.data) as doc:
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 20, 20) == (0, 0, 255)


@pytest.mark.parametrize("extends", [5, 16, 18, 19, 99])
def test_extensions_must_refer_to_an_independent_verified_object_stream(extends):
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(update(initial(), changed(), extends=extends))


def test_a_second_update_cannot_skip_the_first():
    first = update(initial(), changed())
    prev = int(initial().rsplit(b"startxref", 1)[1].split()[0])
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(update(first, changed(), 20, prev=prev))


@pytest.mark.parametrize("extra", [b"/Info 10 0 R", b"/More 11 0 R", b"/Prev 0"])
def test_historical_trailer_cannot_introduce_references(extra):
    source = sections(initial(), change=extra)
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(update(source, changed()))


def test_a_hidden_slot_is_not_a_superseded_slot():
    data = packed({**objects(), 16: stream(GREEN, BOX)}, extra=[(5, changed())])
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(update(data, changed()))
