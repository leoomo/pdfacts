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


def test_revision_id_can_change_but_the_permanent_id_cannot():
    identity = b"/ID [(permanent)(first)]"
    source = sections(initial(), split=True, change=identity, secondary=identity)
    assert snapshot(update(source, changed(), trailer=b"/ID [(permanent)(second)]")).data
    for value in [b"[(changed)(first)]", b"[1 2]", b"[]", b"false", b"[(permanent) 1]"]:
        with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
            snapshot(update(source, changed(), trailer=b"/ID " + value))
    other = sections(initial(), split=True, change=identity, secondary=b"/ID [(permanent)(other)]")
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(update(other, changed(), trailer=b"/ID [(permanent)(second)]"))


@pytest.mark.parametrize("old", [b"/Type /Sig", b"/FT /Sig", b"/ByteRange []", b"/Perms << >>"])
def test_a_signature_marker_in_an_old_slot_still_stops_the_write(old):
    o = objects()
    o[5] = b"<< /Retired << " + old + b" >> >>"
    data = packed({**o, 16: stream(GREEN, BOX)})
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(update(data, changed()))


def test_new_info_reference_requires_ordinary_metadata():
    data = packed(
        {
            **objects(),
            14: b"<< /Title (initial) >>",
            15: b"<< /Title (last) >>",
            16: stream(GREEN, BOX),
        }
    )
    source = sections(data, change=b"/Info 14 0 R")
    result = snapshot(update(source, changed(), trailer=b"/Info 15 0 R"))
    with q.open(io.BytesIO(result.data)) as doc:
        assert str(doc.docinfo.Title) == "last"
    bad = sections(data, change=b"/Info 10 0 R")
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(update(bad, changed(), trailer=b"/Info 15 0 R"))


def test_revision_history_is_bounded():
    data = initial()
    for i in range(15):
        data = update(data, changed(), 18 + i * 2)
    assert snapshot(data).data
    with pytest.raises(p.FlattenFailedError):
        snapshot(update(data, changed(), 48))


def direct_update(data, ref, contents):
    prev = int(data.rsplit(b"startxref", 1)[1].split()[0])
    base = data + b"%d 0 obj\n%s\nendobj\n" % (ref, contents)
    rows = b"".join(b"\1" + off.to_bytes(4, "big") for off in (len(data), len(base)))
    xref = stream(
        rows,
        b"/Type /XRef /Size 19 /Root 1 0 R /Prev %d /Index [%d 1 18 1] /W [1 4 0]" % (prev, ref),
    )
    return base + b"18 0 obj\n%s\nendobj\nstartxref\n%d\n%%%%EOF\n" % (xref, len(base))


def test_latest_direct_appearance_supplies_the_paint():
    result = snapshot(direct_update(initial(), 17, stream(GREEN, BOX)))
    with p.open(result.data) as doc:
        assert _pixel(doc.pages[0].render(pixel_format="rgb"), 20, 20) == (0, 255, 0)


def test_no_superseded_signature_in_a_direct_object():
    source = packed({**objects(), 16: b"<< /Type /Sig >>"})
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(direct_update(source, 16, b"<< >>"))


def test_a_free_row_can_only_link_to_another_free_row():
    data = initial()
    header, rows = data.split(b"8 0 obj\n", 1)
    prefix, rows = rows.split(b"stream\n", 1)
    assert rows[:7] == b"\0" * 5 + b"\xff\xff"

    def free(target):
        return header + b"8 0 obj\n" + prefix + b"stream\n\0" + target.to_bytes(4, "big") + rows[5:]

    assert snapshot(free(9)).data
    for target in [5, 7, 8, 18]:
        with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
            snapshot(free(target))
