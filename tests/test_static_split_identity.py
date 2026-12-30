"""Synthetic complementary xref streams and actual saves (#416)."""

import io
from struct import pack

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build_with_object_stream, stream
from test_flatten_forms import _pixel
from test_flatten_static import BLUE, BOX, FIRST, SECOND
from test_flatten_static_blank import PAPER, objects, snapshot
from test_static_passive_indexes import RED, indexes
from test_static_revisions import GREEN, changed, update

ROOT = b"/Root 1 0 R "
INFO = b"/Info 14 0 R "
PAIR = b"/ID [(file)(initial)]"
PRIMARY = ROOT + INFO + PAIR
LATER = b"/Info 15 0 R /ID [(file)(later)]"
REFUSED = (p.FlattenFailedError, p.DamagedFileError)


def split(
    primary=PRIMARY,
    lower=PAIR,
    *,
    boundary=9,
    start=9,
    extra=None,
    row=None,
    prev=None,
    members=(1, 5, 6),
):
    """Write the upper rows first, then the lower ones, in one save.

    Stream 9 supplies the trailer. Its forward /Prev points to stream 8.
    Padding keeps the offsets fixed when changing the trailer keys.
    """
    o = {
        **objects(),
        14: b"<< /Title (initial) >>",
        15: b"<< /Title (later) >>",
        16: stream(GREEN, BOX),
        **(extra or {}),
    }
    packed = [(n, o.pop(n)) for n in members]
    data = build_with_object_stream(o, packed, {n: i for i, n in enumerate(members)}, 1)
    prefix, table = data.split(b"8 0 obj\n")
    raw = table.split(b"stream\n", 1)[1][: 18 * 7]
    rows = [raw[i : i + 7] for i in range(0, len(raw), 7)]
    high = len(prefix)
    low = high + 512
    rows[8] = pack(">BIH", 1, low, 0)
    rows[9] = pack(">BIH", 1, high, 0)
    if row:
        n, kind, value, slot = row
        rows[n] = pack(">BIH", kind, value, slot)
    top = stream(
        b"".join(rows[start:]),
        b"/Type /XRef /Size 18 /W [1 4 2] /Index [%d %d] /Prev %d "
        % (start, 18 - start, low if prev is None else prev)
        + primary,
    )
    bottom = stream(
        b"".join(rows[:boundary]),
        b"/Type /XRef /Size %d /W [1 4 2] " % boundary + lower,
    )
    part = b"9 0 obj\n%s\nendobj\n" % top
    assert len(part) < 512
    return (
        prefix + part.ljust(512) + b"8 0 obj\n%s\nendobj\nstartxref\n%d\n%%%%EOF\n" % (bottom, high)
    )


@pytest.mark.parametrize("later", [False, True])
@pytest.mark.parametrize("lower", [PAIR, b"/ID [<66696c65> (initial)]", PRIMARY])
def test_one_initial_identity_and_a_distinct_later_save(later, lower):
    data = split(lower=lower)
    if later:
        data = update(data, changed(), trailer=LATER, extends=7)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.warnings == result.generated_appearances == ()
    assert result.static_loss.blank_widgets == 1
    assert result.static_loss.widgets == result.static_loss.fields == 2
    events = [(FIRST, "K"), (SECOND, "F")]
    if not later:
        events.insert(1, (FIRST, "F"))
    assert result.removed_actions == tuple(
        p.RemovedAction(widget=w, event=e, kind="JavaScript") for w, e in events
    )
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        assert "/Prev" not in doc.trailer and "/AcroForm" not in doc.Root
        assert str(doc.docinfo.Title) == ("later" if later else "initial")
        page = doc.pages[0]
        assert page.Contents[1].read_bytes() == PAPER
        assert page.Resources.XObject.PdfactsW0.read_bytes() == (GREEN if later else BLUE)
        assert not doc.get_warnings()
    with p.open(result.data) as doc:
        assert not doc.warnings and p.fields(doc) == p.widgets(doc, 0) == ()
        image = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(image, 20, 20) == ((0, 255, 0) if later else (0, 0, 255))
        assert _pixel(image, 60, 20) == (0, 255, 255)
    for op in (p.FlattenForms(), p.FlattenForms(mode="strict"), p.FlattenForms(mode="compatible")):
        with pytest.raises(p.FlattenFailedError):
            p.EditSession(data).add(op).apply()


@pytest.mark.parametrize(
    "lower",
    [
        b"",
        b"/ID null",
        b"/ID [(file)]",
        b"/ID [(file)(initial)(extra)]",
        b"/ID [(other)(initial)]",
        b"/ID [(file)(later)]",
        b"/ID [(file) true]",
        b"/ID [(file) 13 0 R]",
        b"/ID 13 0 R",
        ROOT + PAIR,
        INFO + PAIR,
        b"/Root null " + PAIR,
        b"/Info null " + PAIR,
        b"/Root 3 0 R " + INFO + PAIR,
        ROOT + b"/Info 15 0 R " + PAIR,
        PAIR + b" /Prev 0",
        PAIR + b" /Perms << >>",
        PAIR + b" /ByteRange []",
        PAIR + b" /SigFlags 1",
        PAIR + b" /AA null",
        PAIR + b" /Encrypt null",
        PAIR + b" /Other 10 0 R",
    ],
)
def test_lower_rows_cannot_supply_a_partial_or_different_identity(lower):
    extra = {13: b"[(file)(initial)]" if lower == b"/ID 13 0 R" else b"(initial)"}
    with pytest.raises(REFUSED):
        snapshot(split(lower=lower, extra=extra))


@pytest.mark.parametrize(
    ("primary", "lower"),
    [
        (ROOT + INFO, b""),
        (ROOT + INFO, PAIR),
        (ROOT + PAIR, PAIR),
        (ROOT + INFO + b"/ID [()(initial)]", b"/ID [()(initial)]"),
        (ROOT + INFO + b"/ID [(file)()]", b"/ID [(file)()]"),
        (ROOT + b"/Info 13 0 R " + PAIR, PAIR),
        (ROOT + b"/Info 8 0 R " + PAIR, PAIR),
    ],
)
def test_primary_must_supply_a_complete_identity(primary, lower):
    with pytest.raises(REFUSED):
        snapshot(split(primary, lower))


def test_catalog_in_upper_rows_with_packed_metadata_in_lower_rows():
    data = split(
        b"/Root 13 0 R /Info 1 0 R " + PAIR,
        extra={13: objects()[1], 1: b"<< /Title (packed) >>"},
    )
    with q.open(io.BytesIO(snapshot(data).data), attempt_recovery=False) as doc:
        assert str(doc.docinfo.Title) == "packed"
        assert "/AcroForm" not in doc.Root
        assert doc.pages[0].Resources.XObject.PdfactsW0.read_bytes() == BLUE


def passive_split():
    # Replace the three action objects with an independent, unused drawing.
    o = objects()
    return split(
        extra={
            1: o[1].replace(b"/Pages", b"/Names 10 0 R /Pages"),
            5: o[5].split(b"/AA")[0] + b">>",
            6: o[6].split(b"/AA")[0] + b">>",
            10: b"<< /AP 11 0 R >>",
            11: b"<< /Names [(unused) 12 0 R] >>",
            12: indexes()[41],
        }
    )


def test_split_table_preserves_passive_art_separately():
    result = snapshot(passive_split())
    assert result.removed_actions == ()
    assert result.static_loss.blank_widgets == 1
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        key, unused = doc.Root.Names.AP.Names
        assert bytes(key) == b"unused" and unused.read_bytes() == RED
        painted = doc.pages[0].Resources.XObject
        assert len(painted) == 1 and painted.PdfactsW0.read_bytes() == BLUE
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"boundary": 8},
        {"boundary": 10},
        {"boundary": 8, "start": 8},  # Secondary indexed only in the primary.
        {"boundary": 10, "start": 10},  # Primary indexed only in the secondary.
        {"row": (8, 1, 1, 0)},
        {"row": (9, 1, 1, 0)},
        {"row": (6, 2, 7, 1)},
        {"row": (13, 0, 1, 0)},
        {"prev": 1},
        {"extra": {13: b"<< /Other 8 0 R >>"}},
        {"extra": {13: b"<< /Other 9 0 R >>"}},
        {"extra": {13: b"<< /Type /Sig /ByteRange [] >>"}},
        {"members": (1, 5, 6, 10)},  # Upper row claims a slot in the lower range.
    ],
)
def test_complete_exclusive_rows_and_verified_slots(kwargs):
    with pytest.raises(REFUSED):
        snapshot(split(**kwargs))


@pytest.mark.parametrize(
    "primary",
    [INFO + PAIR, b"/Root 3 0 R " + INFO + PAIR, ROOT + PAIR, ROOT + INFO],
)
def test_newest_trailer_cannot_supply_the_missing_initial_identity(primary):
    with pytest.raises(REFUSED):
        snapshot(update(split(primary), changed(), trailer=LATER))


def test_only_the_new_trailer_can_refer_to_new_metadata():
    def save(source):
        # Add an ordinary metadata object just before the new object stream.
        metadata = b"18 0 obj\n<< /Title (new) >>\nendobj\n"
        data = update(
            source + metadata,
            changed(),
            number=19,
            trailer=LATER.replace(b"15 0 R", b"18 0 R"),
        )
        prefix, section = data.split(b"20 0 obj\n")
        header, rows = section.split(b"stream\n", 1)
        header = header.replace(b"5 1 19 2", b"5 1 18 3").replace(b"/Length 18", b"/Length 24")
        rows = rows[:6] + pack(">BIB", 1, len(source), 0) + rows[6:]
        return prefix + b"20 0 obj\n" + header + b"stream\n" + rows

    with q.open(io.BytesIO(snapshot(save(split())).data)) as doc:
        assert str(doc.docinfo.Title) == "new"
    with pytest.raises(REFUSED):
        snapshot(save(split(primary=PRIMARY.replace(b"14 0 R", b"18 0 R"))))


def test_supplement_must_match_its_own_revision_not_a_later_one():
    with pytest.raises(REFUSED):
        snapshot(update(split(lower=b"/ID [(file)(later)]"), changed(), trailer=LATER))
    with pytest.raises(REFUSED):
        snapshot(update(split(), changed(), trailer=LATER.replace(b"file", b"else")))


def test_later_save_must_name_the_previous_primary():
    data = split()
    supplement = data.index(b"8 0 obj\n")
    with pytest.raises(REFUSED):
        snapshot(update(data, changed(), prev=supplement, trailer=LATER))
    first = update(data, changed(), trailer=LATER)
    with pytest.raises(REFUSED):
        snapshot(update(first, changed(), 20, prev=data.index(b"9 0 obj\n"), trailer=LATER))


@pytest.mark.parametrize("target", [8, 9])
def test_superseded_slot_cannot_claim_either_split_stream(target):
    source = split(extra={5: b"<< /Other %d 0 R >>" % target})
    with pytest.raises(REFUSED):
        snapshot(update(source, changed(), trailer=LATER))


def test_a_later_revision_is_never_an_id_only_supplement():
    data = update(split(), changed(), trailer=LATER)
    last = data.replace(ROOT + b"/Prev", b"/Prev").replace(b"/Info 15 0 R ", b"")
    with pytest.raises(REFUSED):
        snapshot(last)


@pytest.mark.parametrize(
    "limit", ["max_items_per_page", "max_content_bytes_per_page", "max_objects", "max_bytes"]
)
def test_split_keeps_document_limits(limit):
    with pytest.raises(p.LimitExceededError):
        p.EditSession(split()).add(p.FlattenForms(mode="static")).apply(
            limits=p.Limits(**{limit: 1})
        )
