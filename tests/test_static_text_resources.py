"""Synthetic editing resources, deliberately absent from the actual drawing."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_static_blank import objects, packed, snapshot

DEFAULTS = b"/DR << /Font << /F1 30 0 R >> /Encoding << /E1 31 0 R >> >>"
MARKER = b"/Tx BMC\r\nEMC"
FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 20 20] /Resources << /ProcSet [/PDF] >>"


def resources(*, absent=False):
    o = objects(all_blank=True)
    o[30] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Name /F1 /Encoding 31 0 R >>"
    o[31] = b"<< /Type /Encoding /Differences [66 /B /C 90 /Z] >>"
    for n in (5, 6):
        o[n] = o[n].replace(b"/Rect", DEFAULTS + b" /Rect")
        if not absent:
            o[n] = o[n].replace(b"/Rect", b"/AP << /N 32 0 R >> /Rect")
    if not absent:
        o[32] = stream(MARKER, FORM)
    return o


@pytest.mark.parametrize("absent", [True, False])
@pytest.mark.parametrize("compressed", [True, False])
def test_idle_resources_make_no_page_font_or_text(absent, compressed):
    o = resources(absent=absent)
    data = packed(o) if compressed else build(o, 1)
    result = snapshot(data)
    assert result == snapshot(data)
    assert len(result.removed_actions) == 3
    assert result.static_loss.blank_widgets == (2 if absent else 0)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        assert "/Annots" not in page and "/AcroForm" not in doc.Root
        assert "/Font" not in page.Resources
        assert all(
            obj.get("/Type") not in (q.Name.Font, q.Name.Encoding)
            for obj in doc.objects
            if isinstance(obj, q.Dictionary)
        )
        names = page.Resources.XObject
        assert len(names) == (0 if absent else 2)
        if not absent:
            assert names.PdfactsW0.objgen == names.PdfactsW1.objgen
            assert names.PdfactsW0.read_bytes() == MARKER
            assert list(names.PdfactsW0.Resources.ProcSet) == [q.Name.PDF]
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "old,new",
    [
        (DEFAULTS, b"/DR null"),
        (DEFAULTS, b"/DR << /XObject << >> >>"),
        (b"/F1 30 0 R", b"/F1 31 0 R"),
        (b"/F1 30 0 R", b"/F1 30 1 R"),
        (b"/E1 31 0 R", b"/E1 10 0 R"),
        (b"/E1 31 0 R", b"/E1 30 0 R"),
        (b"/E1 31 0 R", b"/E1 null"),
        (b"/Font <<", b"/Other null /Font <<"),
        (b"/Font <<", b"/Font << /F2 6 0 R"),
        (b"/Rect", b"/MK << /BG [1] >> /Rect"),
        (b"/Rect", b"/AS null /Rect"),
        (b"/Rect", b"/DV (x) /Rect"),
    ],
)
def test_defaults_and_each_widget_are_checked_before_discarding(old, new):
    o = resources()
    assert old in o[6]
    o[6] = o[6].replace(old, new)
    for data in (build(o, 1), packed(o)):
        with pytest.raises(p.FlattenFailedError):
            snapshot(data)


@pytest.mark.parametrize(
    "n,old,new",
    [
        (30, b"/Type1", b"/Type3"),
        (30, b"/Helvetica", b"(Helvetica)"),
        (30, b"/Name", b"/AA << >> /Name"),
        (31, b"/Encoding", b"/Other"),
        (31, b"/Differences", b"/JS (opaque) /Differences"),
        (31, b"/Differences", b"/Other 5 0 R /Differences"),
        (31, b"/B /C", b"/B 5 0 R"),
    ],
)
def test_only_passive_font_and_encoding_targets(n, old, new):
    o = resources()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "draw",
    [
        b"",
        b"q Q",
        b"/Tx BMC 0 g EMC",
        b"/Tx BMC EMC 1 1 1 1 re f",
        b"/Tx BMC EMC %comment",
        b" " * 256 + MARKER,
    ],
)
def test_normal_art_is_not_proven_empty_by_widget_defaults(draw):
    o = resources()
    o[32] = stream(draw, FORM)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_each_widget_must_bind_the_encoding_used_by_its_font():
    o = resources()
    o[6] = o[6].replace(b"/Encoding << /E1 31 0 R >>", b"")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("mapping", [b"null", b"31 0 R", b"<< >>", b"false"])
def test_malformed_resource_group_is_a_refusal(mapping):
    o = resources()
    o[5] = o[5].replace(b"<< /E1 31 0 R >>", mapping)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("part", [b"0 0 R", b"99999 0 R", b"false", b"(F)", b"30 1 R"])
@pytest.mark.parametrize("absent", [True, False])
def test_unresolved_editing_font_never_falls_back_to_other_fonts(part, absent):
    o = resources(absent=absent)
    o[5] = o[5].replace(b"/F1 30 0 R", b"/F1 " + part)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "codes", [b"0 1 /A", b"255 /A /B", b"-1 /A", b"/A /B", b"1 /A 2", b"1 true", b"256 /A"]
)
def test_verify_every_encoding_range(codes):
    o = resources()
    o[31] = o[31].replace(b"66 /B /C 90 /Z", codes)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_a_shared_marker_is_still_checked_against_the_second_value():
    o = resources()
    o[6] = o[6].replace(b"/Rect", b"/V (second) /Rect")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
