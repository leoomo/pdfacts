"""Current and historical definitions across storage kinds, byte-built (#460)."""

import io
import zlib

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build_with_object_stream, stream
from test_flatten_static import BOX, FIRST, SECOND
from test_flatten_static_blank import PAPER, objects, sections, snapshot
from test_static_revisions import GREEN, changed
from test_static_role_history import _replace
from test_static_text_events import BLUE, VALIDATE, event_form


def history(*, packed, reverse, split, old, current):
    # Object 5 is a packed field, 16 is its new drawing, 13 is a
    # dictionary outside the catalog. Each changes storage location.
    items = objects()
    items[13] = old
    items[16] = stream(BLUE, BOX)
    members = [(n, items.pop(n)) for n in ((1, 5, 13) if packed else (1, 5))]
    data = build_with_object_stream(
        items, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )
    if split:
        data = sections(data, split=True)
    number = 18
    edits = [(5, changed(), True), (16, stream(GREEN, BOX), False), (13, current, packed)]
    for slot, value, compressed in reversed(edits) if reverse else edits:
        data = _replace(data, slot, value, number, compressed)
        number += 1 + int(compressed)
    return data


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("split", [False, True])
def test_one_live_definition_per_number(packed, reverse, split):
    data = history(
        packed=packed,
        reverse=reverse,
        split=split,
        old=b"<< /Old [5 0 R 7 0 R 10 0 R] >>",
        current=b"<< >>",
    )
    result = snapshot(data)
    assert result.removed_actions == (
        p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),
        p.RemovedAction(widget=SECOND, event="F", kind="JavaScript"),
    )
    assert result.static_loss.blank_widgets == 1
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        assert "/Prev" not in doc.trailer and "/AcroForm" not in doc.Root
        assert all(e.type != 2 for e in doc.get_xref_table().values())
        assert [x.read_bytes() for x in doc.pages[0].Resources.XObject.values()] == [GREEN]
        assert not doc.get_warnings()


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("target", [5, 7, 8, 10])
def test_even_an_unlisted_current_owner_counts(packed, reverse, target):
    data = history(
        packed=packed,
        reverse=reverse,
        split=True,
        old=b"<< >>",
        current=b"<< /Extra [<< /Pointer %d 0 R >>] >>" % target,
    )
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_superseded_declarations_still_undergo_protection_checks(packed, reverse):
    data = history(
        packed=packed,
        reverse=reverse,
        split=False,
        old=b"<< /Old [<< /Nested << /FT /Sig >> >>] >>",
        current=b"<< >>",
    )
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(data)


@pytest.mark.parametrize("deflate", [False, True])
def test_containers_events_and_art_share_one_exact_decoded_limit(deflate):
    items = event_form()
    catalog = items.pop(1)
    size = 8 * 1024 * 1024
    # The builder writes one packed member with a four-byte header and
    # one trailing space. The 23 cross-reference entries are 7 bytes each.
    overhead = len(b"1 0 " + catalog + b" ") + 23 * 7 + len(PAPER) + len(BLUE)
    for action, payload in [(10, 20), (11, 21), (12, 22)]:
        items[action] = VALIDATE.replace(b"15 0 R", b"%d 0 R" % payload)
        items[payload] = stream(zlib.compress(b"x" * size), b"/Filter /FlateDecode")

    def source(extra):
        items[15] = stream(zlib.compress(b"x" * (size - overhead + extra)), b"/Filter /FlateDecode")
        return build_with_object_stream(items, [(1, catalog)], {1: 0}, 1, deflate=deflate)

    assert len(snapshot(source(0)).removed_actions) == 4
    with pytest.raises(p.FlattenFailedError, match="excessive content stream"):
        snapshot(source(1))
