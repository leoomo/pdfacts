"""Synthetic static copies with blank widgets and packed declarations (#388)."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_forms import _pixel
from test_flatten_static import ACTION, BLUE, FIRST, SECOND, form, static

PAPER = b"0 1 1 rg 0 0 100 50 re f"
HINT = b"/TU (label-sentinel) /MK << >>"
NORMAL = b"/AP << /N 8 0 R >>"
BLANK = b"/Ff 12587008 /Q 2 /MaxLen 40 /DA (/Helv 0 Tf 0 g) " + HINT


def objects(*, all_blank=False, extra=b""):
    o = form()
    o[1] = o[1].replace(b"/Fields", b"/DA (/Helv 12 Tf) /DR << >> /Q 0 /Fields")
    o[3] = o[3].replace(b"/Annots", b"/Contents 4 0 R /Annots")
    o[4] = stream(PAPER)
    o[6] = o[6].replace(NORMAL, BLANK + b" " + extra)
    del o[8]
    if all_blank:
        o[5] = (
            o[5]
            .replace(b"/V (value-sentinel)", b"/V () /DV <>")
            .replace(b"/AP << /N 7 0 R >>", b"")
        )
    else:
        o[5] = o[5].replace(b"/N 7", b"/N 17")
        o[17] = o[7]
    del o[7]
    return o


def packed(o, *, extra=(), deflate=True):
    o = o.copy()
    members = [(n, o.pop(n)) for n in (1, 5, 6, 10, 11, 12)]
    return build_with_object_stream(
        o, members + list(extra), {n: i for i, (n, _) in enumerate(members)}, 1, deflate=deflate
    )


def sections(data, *, split=False, change=b"", secondary=b"", invalid=None):
    """Build new xref streams from the byte builder's [1 4 2] records.

    Object 8 owns the high range. Its optional /Prev names object 9
    which covers the low range. Both streams use PNG Up prediction.
    """
    prefix, tail = data.split(b"8 0 obj\n")
    size = int(tail.split(b"/Size ")[1].split()[0])
    rows = tail.split(b"stream\n", 1)[1][: size * 7]
    assert len(rows) == 7 * size
    if invalid == "free":
        rows = b"\x00\x00\x00\x00\x00\x00\x01" + rows[7:]

    def xref(number, start, count, raw, extra):
        previous = bytes(7)
        buf = bytearray()
        for i in range(0, len(raw), 7):
            row = raw[i : i + 7]
            buf.append(0 if invalid == "prediction" and not i else 2)
            buf.extend((v - b) % 256 for v, b in zip(row, previous, strict=True))
            previous = row
        return (
            b"%d 0 obj\n" % number
            + stream(
                zlib.compress(buf),
                b"/Type /XRef /Size %d /Root 1 0 R /Index [%d %d] /W [1 4 2] "
                % (start + count, start, count)
                + b"/Filter /FlateDecode /DecodeParms << /Columns 7 /Predictor 12 >> "
                + extra,
            )
            + b"\nendobj\n"
        )

    start = len(prefix)
    if split:
        # Keep the second section offset fixed by padding the first.
        offset = start + 512
        rows = rows[: 9 * 7] + b"\x01" + offset.to_bytes(4) + b"\0\0" + rows[10 * 7 :]
        part = xref(8, 8, size - 8, rows[56:], b"/Prev %d " % offset + change)
        entries = part.ljust(512, b" ") + xref(9, 0, 8, rows[:56], secondary)
    else:
        entries = xref(8, 0, size, rows, change)
    return prefix + entries + b"startxref\n%d\n%%%%EOF\n" % start


def snapshot(data):
    return p.EditSession(data).add(p.FlattenForms(mode="static")).apply()


@pytest.mark.parametrize("pack", ["plain", "packed", "predicted", "split"])
@pytest.mark.parametrize("all_blank", [False, True])
def test_verified_blank_omits_only_its_paint_and_reports_actions(pack, all_blank):
    o = objects(all_blank=all_blank)
    data = build(o, 1) if pack == "plain" else packed(o)
    if pack in ("predicted", "split"):
        data = sections(data, split=pack == "split")
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.generated_appearances == result.warnings == ()
    assert result.removed_actions == (
        p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),
        p.RemovedAction(widget=FIRST, event="F", kind="JavaScript"),
        p.RemovedAction(widget=SECOND, event="F", kind="JavaScript"),
    )
    assert "sentinel" not in repr(result)
    with p.open(result.data) as doc:
        assert p.fields(doc) == p.widgets(doc, 0) == p.annotations(doc, 0) == ()
        rgb = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(rgb, 20, 20) == ((0, 255, 255) if all_blank else (0, 0, 255))
        assert _pixel(rgb, 60, 20) == (0, 255, 255)
    with q.open(io.BytesIO(result.data)) as pdf:
        page = pdf.pages[0]
        assert "/AcroForm" not in pdf.Root and "/Annots" not in page.obj
        assert page.Contents[1].read_bytes() == PAPER
        call = b"" if all_blank else b"q 1 0 0 1 10 10 cm /PdfactsW0 Do Q\n"
        assert page.Contents[-1].read_bytes() == b"\nn Q\n" + call
        assert len(page.Resources.XObject) == int(not all_blank)
        if not all_blank:
            assert page.Resources.XObject.PdfactsW0.read_bytes() == BLUE
        assert all(
            not set(o.keys()) & {"/AA", "/JS", "/TU", "/FT"}
            for o in pdf.objects
            if isinstance(o, q.Dictionary)
        )
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError):
            p.EditSession(data).add(p.FlattenForms(mode=mode)).apply()


def test_superseded_static_refusal_and_no_action_control():
    o = form()
    o[6] = o[6].replace(NORMAL, b"")
    assert static(o).removed_actions[-1].widget == SECOND
    o = form(False)
    o[6] = o[6].replace(NORMAL, HINT)
    assert static(o).removed_actions == ()
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError):
            p.EditSession(build(o, 1)).add(p.FlattenForms(mode=mode)).apply()


@pytest.mark.parametrize(
    "extra",
    [
        b"/V ( )",
        b"/DV (x)",
        b"/V <feff>",
        b"/V null",
        b"/DV null",
        b"/V 999 0 R",
        b"/RV ()",
        b"/V /Off",
        b"/AP null",
        b"/AP 999 0 R",
        b"/AP << >>",
        b"/AS null",
        b"/AS /Off",
        b"/Border [0 0 0]",
        b"/BS << /W 0 >>",
        b"/A null",
        b"/Parent null",
        b"/AA null",
        b"/AA << /V 10 0 R >>",
        b"/Ff 8192",
        b"/F 6",
        b"/StructParent 7",
        b"/TU null",
    ],
)
def test_never_infer_blank_from_missing_resolved_artwork(extra):
    o = objects(extra=extra)
    with pytest.raises(p.FlattenFailedError) as failed:
        snapshot(packed(o))
    assert "sentinel" not in str(failed.value)


@pytest.mark.parametrize(
    ("n", "old", "new"),
    [
        (6, HINT, b"/TU null"),
        (6, HINT, b"/TU 13 0 R"),
        (6, HINT, b"/TU /Name"),
        (6, HINT, b"/MK null"),
        (6, HINT, b"/MK << /BG [1] >>"),
        (6, HINT, b"/MK << /BC null >>"),
        (6, HINT, b"/MK << /CA (label-sentinel) >>"),
        (6, b"(two)", b"(one)"),
        (6, b"12587008", b"8192"),
        (6, b"/MaxLen 40", b"/MaxLen 0"),
        (6, b"/Q 2", b"/Q 3"),
        (6, b"/F 12 0 R", b"/F 10 0 R"),
        (1, b"/DR << >>", b"/DR null"),
        (1, b"/Q 0", b"/Q 3"),
        (1, b"/DA (/Helv 12 Tf)", b"/DA (text)"),
        (1, b"/Fields", b"/NeedAppearances true /Fields"),
        (1, b"/Fields", b"/DV (lost) /Fields"),
        (1, b"/Pages", b"/OpenAction [3 0 R /Fit] /Pages"),
        (1, b"/Pages", b"/MarkInfo << /Marked true >> /Pages"),
        (1, b"/Pages", b"/Other 12 0 R /Pages"),
        (1, b"/Pages", b"/Other 6 0 R /Pages"),
        (1, b"/Pages", b"/Other 7 0 R /Pages"),
        (1, b"/Pages", b"/Other 8 0 R /Pages"),
        (12, ACTION, ACTION[:-2] + b"/Next null >>"),
    ],
)
def test_packed_field_form_and_ownership_refusals(n, old, new):
    o = objects()
    o[13] = b"(label-sentinel)"
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError) as failed:
        snapshot(packed(o))
    assert "sentinel" not in str(failed.value)


@pytest.mark.parametrize("bad", [b"<< /S /JavaScript /JS (hidden) >>", b"[12 0 R]", b"null"])
def test_unindexed_object_stream_slots_are_not_skipped(bad):
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(objects(), extra=[(24, bad)]))


@pytest.mark.parametrize(
    "extra", [b"/Info 10 0 R", b"/Other null", b"/AA null", b"/Info 6 0 R", b"/XRefStm 123"]
)
def test_xref_trailer_is_checked(extra):
    with pytest.raises(p.FlattenFailedError):
        snapshot(sections(packed(objects()), change=extra))


def test_changed_save_cannot_add_paint_or_retain_action(monkeypatch):
    original = QpdfDocument.write_flattened

    def changed(*args):
        written = original(*args)
        with q.open(io.BytesIO(written.data)) as pdf:
            pdf.pages[0].Contents[-1].write(b"\nn Q\n0 g 50 10 20 20 re f\n")
            saved = io.BytesIO()
            pdf.save(saved, compress_streams=False)
        return replace(written, data=saved.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(objects(all_blank=True)))


def test_packed_indirect_form_and_detached_action_need_exact_ownership():
    o = objects()
    o[1] = b"<< /Type /Catalog /Pages 2 0 R /AcroForm 15 0 R >>"
    o[15] = b"<< /Fields 14 0 R /DA (/Helv 0 Tf) >>"
    o[14] = b"[6 0 R 5 0 R]"
    o[13] = ACTION
    o[16] = b"[5 0 R 6 0 R]"
    o[3] = o[3].replace(b"[5 0 R 6 0 R]", b"16 0 R")

    def data(objects):
        plain = objects.copy()
        slots = [(n, plain.pop(n)) for n in (1, 5, 6, 10, 11, 12, 13, 14, 15, 16)]
        return build_with_object_stream(plain, slots, {n: i for i, (n, _) in enumerate(slots)}, 1)

    result = snapshot(data(o))
    assert len(result.removed_actions) == 3
    assert b"sentinel" not in result.data
    for target in (5, 10, 13, 14, 15, 16):
        with pytest.raises(p.FlattenFailedError):
            snapshot(data({**o, 18: b"<< /Extra %d 0 R >>" % target}))


@pytest.mark.parametrize("bad", [b"/Info 10 0 R", b"/Info 6 0 R", b"/Unused null", b"/Prev 1"])
def test_secondary_section_is_part_of_the_same_proof(bad):
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(sections(packed(objects()), split=True, secondary=bad))


@pytest.mark.parametrize("invalid", ["prediction", "free"])
def test_unverified_xref_rows(invalid):
    with pytest.raises(p.FlattenFailedError):
        snapshot(sections(packed(objects()), invalid=invalid))


def test_secondary_section_cannot_supply_a_different_identity():
    with pytest.raises(p.FlattenFailedError):
        snapshot(
            sections(
                packed(objects()), split=True, change=b"/ID [(a)(b)]", secondary=b"/ID [(c)(d)]"
            )
        )


def test_cross_reference_membership_requires_the_exact_indices():
    o = objects()
    members = [(n, o.pop(n)) for n in (1, 5, 6, 10, 11, 12)]
    indices = {n: i for i, (n, _) in enumerate(members)}
    for bad in ({**indices, 11: 5, 12: 4}, {**indices, 10: 3, 11: 3}):
        data = build_with_object_stream(o, members, bad, 1, deflate=True)
        with pytest.raises(p.FlattenFailedError):
            snapshot(data)


def test_compressed_and_conventional_blanks_keep_the_same_limits():
    o = objects()
    for data in (build(o, 1), packed(o)):
        for name in (
            "max_items_per_page",
            "max_content_bytes_per_page",
            "max_objects",
            "max_bytes",
        ):
            with pytest.raises(p.LimitExceededError):
                p.EditSession(data).add(p.FlattenForms(mode="static")).apply(
                    limits=p.Limits(**{name: 1})
                )


@pytest.mark.parametrize("key", ["TU", "V", "DV"])
def test_only_direct_blank_strings_are_supported(key):
    o = objects()
    o[6] = o[6].replace(HINT, b"/" + key.encode() + b" 14 0 R")
    o[14] = b"()"
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))


def test_alternate_names_of_painted_siblings_must_also_be_verified():
    o = objects()
    o[5] = o[5][:-2] + b"/TU 13 0 R >>"
    o[13] = b"(label-sentinel)"
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))


@pytest.mark.parametrize("junk", [b" null", b" << /AA null >>", b" stream\npayload\nendstream"])
def test_only_one_complete_value_per_packed_slot(junk):
    o = objects()
    o[12] += junk
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))


def test_decoded_and_graph_limits_include_the_packed_declarations():
    o = objects()
    o[12] += b" " * (8 * 1024 * 1024)
    with pytest.raises(p.FlattenFailedError, match="excessive static container"):
        snapshot(packed(o))
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed({**objects(), 4096: b"1"}))
    for value in (b"[" * 34 + b"1" + b"]" * 34, b"[" + (b"[" + b"1 " * 4096 + b"]") * 33 + b"]"):
        o = objects()
        o[1] = o[1][:-2] + b"/Extra " + value + b" >>"
        with pytest.raises(p.FlattenFailedError, match="excessive static object graph"):
            snapshot(packed(o))


def test_no_missing_checkbox_art_or_unlisted_containers():
    o = objects()
    o[5] = b"<< /T (one) /FT /Btn /F 4 /Rect [10 10 30 30] /Subtype /Widget /AS /Off >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))
    o = objects()
    o[18] = stream(b"19 0 null", b"/Type /ObjStm /N 1 /First 5")
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))


@pytest.mark.parametrize(
    "change", ["blank", "action", "resources", "commands", "geometry", "receipt", "hidden"]
)
def test_reopen_checks_the_complete_plan(monkeypatch, change):
    original = QpdfDocument.write_flattened

    def changed(*args):
        written = original(*args)
        if change == "receipt":
            return replace(written, removed=tuple(t for t in written.removed if t.widget != (6, 0)))
        with q.open(io.BytesIO(written.data)) as pdf:
            page = pdf.pages[0]
            if change == "hidden":
                pdf.Root.Extra = pdf.make_stream(b"20 0 << /AA null >>")
                pdf.Root.Extra.Type = q.Name.ObjStm
                pdf.Root.Extra.N = 1
                pdf.Root.Extra.First = 5
            elif change == "blank":
                page.Contents[-1].write(page.Contents[-1].read_bytes() + b"q /PdfactsW0 Do Q\n")
            elif change == "action":
                pdf.Root.Extra = pdf.make_indirect(
                    q.Dictionary(S=q.Name.JavaScript, JS=q.String("opaque"))
                )
            elif change == "resources":
                page.Resources.XObject.PdfactsW0.Resources.Test = 1
            elif change == "commands":
                page.Contents[-1].write(b"\nn Q\n")
            else:
                page.MediaBox = [0, 0, 110, 50]
            saved = io.BytesIO()
            pdf.save(saved, compress_streams=False)
        return replace(written, data=saved.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(objects()))
