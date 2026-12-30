"""One real space character in byte-built synthetic text appearances (#537)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_fill_fonts import _font
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import gate
from test_static_rgb_text import CLIP, RES, saved
from test_static_text_resources import DEFAULTS, resources

PLAIN = b"/Tx BMC BT /Local 10 Tf 0 g 0 g 3 6 Td ( ) Tj ET EMC"
CLIPPED = CLIP + b"BT /Local 10 Tf 0 g 3 6 Td ( ) Tj ET Q EMC"
UNTYPED = RES.replace(b"/Subtype /Form ", b"").replace(b"/PDF /Text", b"/PDF")
SLOT = p.AnnotationRef(
    page_index=1, annotation_index=0, kind="Widget", object_number=6, generation=0
)


def two_pages(*, legacy=False, rights=0):
    o = saved()
    o[1] = o[1].replace(b"6 0 R 5 0 R", b"13 0 R")
    o[2] = o[2].replace(b"[3 0 R] /Count 1", b"[3 0 R 15 0 R] /Count 2")
    o[3] = b"<< /Type /Page /Parent 2 0 R /Resources << >> /Contents 4 0 R /Annots [5 0 R] >>"
    o[15] = o[3].replace(b"[5 0 R]", b"[6 0 R]")
    o[13] = b"<< /FT /Tx /T (input) /DA (/Local 0 Tf 0 g) /V ( ) /Kids [6 0 R 5 0 R] >>"
    o[5] = (
        b"<< /Parent 13 0 R /Subtype /Widget /F 4 /Rect [10 10 30 30] "
        b"/DA (/Local 10 Tf 0 g) /AP << /N 7 0 R >> >>"
    )
    o[6] = o[5].replace(b"7 0 R", b"8 0 R").replace(b"/DA", DEFAULTS + b" /DA")
    defaults = resources(absent=True)
    o[30], o[31] = defaults[30], defaults[31]
    o[7], o[8] = stream(CLIPPED, RES), stream(PLAIN, UNTYPED)
    o[10] = o[10].replace(b"/WinAnsiEncoding", b"14 0 R")
    o[14] = b"<< /Type /Encoding /BaseEncoding /MacRomanEncoding /Differences [60 /less /equal] >>"
    body = _font(rights=rights)
    if legacy:
        body = b"true" + body[4:]
    o[12] = stream(body, b"/Length1 %d" % len(body))
    return o


@pytest.mark.parametrize("legacy", [False, True])
def test_space_is_painted_from_original_resources_and_is_not_a_blank(legacy):
    data = build(two_pages(legacy=legacy), 1)
    result = snapshot(data)
    assert result.static_loss.normalized_spaces == (SLOT,)
    assert not result.static_loss.blank_widgets and not result.static_loss.normalized_markers
    assert not result.generated_appearances
    with (
        q.open(io.BytesIO(result.data), attempt_recovery=False) as doc,
        q.open(io.BytesIO(data)) as original,
    ):
        left, right = (page.Resources.XObject.PdfactsW0 for page in doc.pages)
        assert left.read_bytes() == CLIPPED and right.read_bytes() == PLAIN
        assert left.Resources.Font.Local.objgen == right.Resources.Font.Local.objgen
        source = original.pages[1].Annots[0].AP.N
        assert "/Subtype" not in source and right.Subtype == q.Name.Form
        assert (
            right.Resources.Font.Local.FontDescriptor.FontFile2.read_bytes()
            == source.Resources.Font.Local.FontDescriptor.FontFile2.read_bytes()
        )
        assert "/AcroForm" not in doc.Root and not doc.get_warnings()
    gate.verify_placements(data, result)
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError):
            p.EditSession(data).add(p.FlattenForms(mode=mode)).apply()


@pytest.mark.parametrize(
    "n,old,new",
    [
        (13, b"( )", b"()"),
        (13, b"( )", b"(a)"),
        (13, b"/V", b"/DV ( ) /V"),
        (5, b"/F 4", b"/F 0"),
        (6, b"/F 4", b"/F 0"),
        (5, b"/Local 10", b"/Local 11"),
        (6, b"/Local 10", b"/F1 10"),
        (6, b"/F1 30", b"/Local 30"),
        (8, b"/Local 10 0 R", b"/Other 10 0 R"),
        (1, b"/Local 10", b"/Local 30"),
        (10, b"/Local", b"/Other"),
        (10, b"500 ", b"0 "),
        (14, b"60 /less", b"32 /space"),
        (14, b"60 /less", b"31 /less"),
        (14, b"60 /less", b"256 /less"),
        (14, b"/MacRomanEncoding", b"/Other"),
        (14, b"/Differences", b"/Private null /Differences"),
        (11, b"/Flags 32", b"/Flags 4"),
        (11, b"/Synthetic", b"/Other"),
        (12, b"true", b"OTTO"),
    ],
)
def test_ambiguous_value_font_or_presentation_still_refuses(n, old, new):
    o = two_pages(legacy=True)
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("n", [7, 8])
@pytest.mark.parametrize(
    "change", [b"(A) Tj", b"() Tj", b"(  ) Tj", b"( ) Tj ( ) Tj", b"0 0 1 1 re f ( ) Tj"]
)
def test_check_every_show(n, change):
    o = two_pages()
    program, header = (CLIPPED, RES) if n == 7 else (PLAIN, UNTYPED)
    o[n] = stream(program.replace(b"( ) Tj", change), header)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("ref", [7, 8, 10, 11, 12, 14])
def test_extra_incoming_reference_even_if_unreachable(ref):
    o = two_pages()
    o[40] = b"[%d 0 R]" % ref
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("legacy", [False, True])
def test_preservation_never_relaxes_embedding_restrictions(legacy):
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(two_pages(legacy=legacy, rights=2), 1))


def test_legacy_header_does_not_change_rgb_group_or_fill_contract():
    from pdfacts.backends.protocols import EngineFailure
    from pdfacts.backends.truetype import check_saved_program, read_font

    legacy = b"true" + _font()[4:]
    with pytest.raises(EngineFailure):
        read_font(legacy, " ")
    with pytest.raises(EngineFailure):
        check_saved_program(legacy)
    o = saved()
    o[12] = stream(legacy, b"/Length1 %d" % len(legacy))
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "damage",
    [
        "typ1",
        "ttcf",
        "CFF ",
        "rights",
        "bitmap",
        "size",
        "empty",
        "large",
        "duplicate",
        "overlap",
        "range",
        "zero",
        "length",
        "missing",
        "private",
    ],
)
def test_legacy_header_still_needs_full_directory_and_allowed_rights(damage):
    import struct

    o = two_pages()
    program = bytearray(_font(rights={"rights": 4, "bitmap": 512}.get(damage, 0)))
    program[:4] = damage.encode() if damage in {"typ1", "ttcf"} else b"true"
    if damage in {"empty", "large"}:
        struct.pack_into(">H", program, 4, 0 if damage == "empty" else 129)
    if damage in {"missing", "CFF "}:
        pos = program.index(b"glyf" if damage == "missing" else b"name")
        program[pos : pos + 4] = b"NONE" if damage == "missing" else b"CFF "
    if damage == "duplicate":
        program[28:32] = program[12:16]
    if damage == "overlap":
        program[36:40] = program[20:24]
    if damage == "range":
        struct.pack_into(">I", program, 20, len(program) + 32)
    if damage == "zero":
        struct.pack_into(">I", program, 24, 0)
    size = (4 * 1024 * 1024 + 1) if damage == "size" else len(program) + int(damage == "length")
    extra = b"/Other null" if damage == "private" else b""
    o[12] = stream(bytes(program), b"/Length1 %d " % size + extra)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("damage", ["kind", "show", "font", "encoding", "split"])
def test_reopen_checks_the_selected_program_and_aliases(monkeypatch, damage):
    original = QpdfDocument.write_flattened

    def changed(*args):
        answer = original(*args)
        if damage == "kind":
            (entry,) = answer.normalized
            return replace(answer, normalized=(entry._replace(space=False),))
        with q.open(io.BytesIO(answer.data)) as doc:
            target = doc.pages[1].Resources.XObject.PdfactsW0
            fonts = target.Resources.Font
            if damage == "split":
                fonts.Local = doc.make_indirect(q.Dictionary(dict(fonts.Local.items())))
            elif damage == "show":
                target.write(PLAIN.replace(b"( )", b"(A)"))
            elif damage == "encoding":
                fonts.Local.Encoding.Differences[0] = 32
            else:
                fonts.Local.Widths[0] = 499
            buf = io.BytesIO()
            doc.save(buf, compress_streams=False)
        return replace(answer, data=buf.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(two_pages(), 1))


def test_gate_rejects_relabelled_space_and_conflicting_receipts():
    data = build(two_pages(), 1)
    result = snapshot(data)
    loss = result.static_loss
    with pytest.raises(ValueError):
        replace(loss, normalized_markers=(SLOT,))
    wrong = replace(loss, normalized_spaces=(), normalized_markers=(SLOT,))
    with pytest.raises(gate.VerificationError, match="wrong normalized spaces"):
        gate.verify_placements(data, replace(result, static_loss=wrong))


@pytest.mark.parametrize("legacy", [True, False])
def test_original_and_saved_space_preserve_blue_page_in_both_views(legacy):
    data = build(two_pages(legacy=legacy), 1)
    result = snapshot(data)
    gate.inert_walk(data)
    gate.inert_walk(result.data)
    for printing in (False, True):
        for scale in gate.SCALES:
            for index in (0, 1):
                before = gate.render(data, index, True, scale, printing=printing)
                after = gate.render(result.data, index, False, scale, printing=printing)
                for image in (before, after):
                    assert image.shape == (int(50 * scale), int(100 * scale), 3)
                    assert (image == (0, 0, 255)).all()


def test_each_untyped_sibling_keeps_its_own_call():
    o = two_pages()
    o[5] = o[5].replace(b"/DA", DEFAULTS + b" /DA")
    o[7] = stream(CLIPPED, UNTYPED)
    data = build(o, 1)
    result = snapshot(data)
    other = replace(SLOT, page_index=0, object_number=5)
    assert result.static_loss.normalized_spaces == (other, SLOT)
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data)) as doc:
        assert [page.Resources.XObject.PdfactsW0.read_bytes() for page in doc.pages] == [
            CLIPPED,
            PLAIN,
        ]


@pytest.mark.parametrize("legacy", [False, True])
def test_saved_space_fixture_and_copy_repeat_across_epochs(monkeypatch, legacy):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1609459200")
    first = build(two_pages(legacy=legacy), 1)
    copy = snapshot(first)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1704067200")
    second = build(two_pages(legacy=legacy), 1)
    assert first == second
    assert snapshot(second).data == copy.data
