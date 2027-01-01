"""Synthetic page streams and mark geometry from the construction (#703)."""

import io

import pikepdf
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream

BOX = p.Rect(10, 10, 30, 30)


def document(*parts, signed=False, two=False):
    kids = b"3 0 R 4 0 R" if two else b"3 0 R"
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents [%s] >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R " + (b"/Perms << >>" if signed else b"") + b">>",
        2: b"<< /Type /Pages /Count %d /Kids [%s] /Resources << /ProcSet [/PDF] >> >>"
        % (2 if two else 1, kids),
        3: page % b" ".join(b"%d 0 R" % i for i in range(5, 5 + len(parts))),
        **{i: stream(data) for i, data in enumerate(parts, 5)},
    }
    if two:
        objects[4] = page % b"5 0 R"
    return build(objects, 1)


def mark(index=0, kind="FILL", box=BOX):
    return p.PlaceMark(index, box, p.MarkKind[kind])


def points(path):
    return [[(pt.x, pt.y) for seg in sub.segments for pt in seg.points] for sub in path.subpaths]


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("FILL", [[(13, 13), (27, 13), (27, 27), (13, 27), (13, 13)]]),
        ("CHECK", [[(13, 21), (18, 15), (27, 26)]]),
        ("CROSS", [[(13, 13), (27, 27)], [(13, 27), (27, 13)]]),
    ],
)
def test_mark(kind, expected):
    op = p.PlaceMark(0, BOX, p.MarkKind[kind], colour=p.DeviceColour((1.0, 0.0, 0.0)))
    data = p.EditSession(document(b"1 1 2 2 re f")).add(op).apply().data
    with p.open(data) as doc:
        old, new = p.paths(doc, 0)
        assert old.subpaths[0].rect == p.Rect(1, 1, 3, 3)
        assert points(new) == expected
        red = p.DisplayColour(255, 0, 0, 255)
        if kind == "FILL":
            assert new.fill == p.FillRule.NONZERO and not new.stroke and new.fill_colour == red
        else:
            assert new.stroke and new.fill is None and new.stroke_colour == red
            assert new.line_cap == p.LineCap.ROUND and new.line_join == p.LineJoin.ROUND
            assert new.line_width == pytest.approx(2.4)


@pytest.mark.parametrize(
    "parts,depth",
    [
        ((b"2 0 0 2 0 0 cm q",), 1),
        ((b"q 2 0 0 2 0 0 cm q",), 2),
        ((b"q 2 0 0 2 0 0 cm", b"Q"), 0),
        ((b"q 2 0 0 2 0 0 cm",), 1),
    ],
)
def test_balance(parts, depth):
    data = p.EditSession(document(*parts)).add(mark()).apply().data
    with p.open(data) as doc:
        (path,) = p.paths(doc, 0)
        assert path.subpaths[0].rect == p.Rect(13, 13, 27, 27)
    with pikepdf.open(io.BytesIO(data)) as pdf:
        first, *middle, last = pdf.pages[0].Contents
        assert first.read_bytes().strip() == b"q"
        assert tuple(s.read_bytes() for s in middle) == parts
        assert last.read_bytes().split()[: depth + 1] == [b"Q"] * (depth + 1)


@pytest.mark.parametrize("part,reason", [(b"Q q", "without"), (b"<< 1 q", "uncertain")])
def test_refuse_walk(part, reason):
    with pytest.raises(p.OverlayFailedError, match=reason):
        p.EditSession(document(part)).add(mark()).apply()


def test_resources():
    data = p.EditSession(document(b"1 1 2 2 re f", two=True)).add(mark()).apply().data
    with pikepdf.open(io.BytesIO(data), inherit_page_attributes=False) as pdf:
        a, b = pdf.pages
        assert list(a.Resources.ProcSet) == [pikepdf.Name.PDF]
        assert "/Resources" not in b.obj and list(b.Parent.Resources.ProcSet) == [pikepdf.Name.PDF]
        assert len(b.Contents) == 1 and b.Contents[0].read_bytes() == b"1 1 2 2 re f"


def test_order():
    session = p.EditSession(document(b"", two=True))
    data = session.add(mark(1)).add(mark(0, "CROSS")).add(mark(1, "CHECK")).apply().data
    with p.open(data) as doc:
        (a,) = p.paths(doc, 0)
        b, c = p.paths(doc, 1)
        assert len(a.subpaths) == 2 and b.fill is not None and c.stroke


def test_invalid():
    with pytest.raises(ValueError):
        mark(box=p.Rect(0, 0, 0, 2))
    with pytest.raises(ValueError):
        p.PlaceMark(0, BOX, p.MarkKind.FILL, colour=p.DeviceColour(()))


def test_refusals():
    for op in [mark(-1), mark(1), mark(box=p.Rect(10, 10, 201, 30))]:
        with pytest.raises(p.OverlayFailedError):
            p.EditSession(document()).add(op).apply()
    with pytest.raises(p.OverlayFailedError, match="signature"):
        p.EditSession(document(signed=True)).add(mark()).apply()
    ref = p.FieldRef(object_number=5, generation=0, path=None)
    for op in (p.Fill(ref, True), p.Rewrite(), p.Decrypt(), p.FlattenForms()):
        with pytest.raises(p.OverlayFailedError):
            p.EditSession(document()).add(op).add(mark()).apply()


@pytest.mark.parametrize("part", [b"12", b"[ [1] n q ] pop", b"BI /W 2 ID"])
def test_incomplete_or_hidden_operands(part):
    with pytest.raises(p.OverlayFailedError, match="uncertain"):
        p.EditSession(document(part)).add(mark()).apply()


def test_form_state_is_local():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
            b" /Resources << /XObject << /F 5 0 R >> >> >>",
            4: stream(b"/F Do % q Q q"),
            5: stream(b"2 0 0 2 0 0 cm q", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"),
        },
        1,
    )
    result = p.EditSession(data).add(mark()).apply()
    with pikepdf.open(io.BytesIO(result.data)) as pdf:
        assert pdf.pages[0].Contents[-1].read_bytes().split()[:2] == [b"Q", b"n"]


@pytest.mark.parametrize(
    "damage", ["other", "resource", "original", "suffix", "count", "unreadable"]
)
def test_verify_saved_pages(monkeypatch, damage):
    write = QpdfDocument.write_pages

    def corrupt(self, additions):
        data, expected = write(self, additions)
        if damage == "unreadable":
            return b"broken", expected
        with pikepdf.open(io.BytesIO(data), inherit_page_attributes=False) as pdf:
            a, b = pdf.pages
            if damage == "other":
                b.Contents = pdf.make_stream(b"")
            elif damage == "resource":
                a.Resources.ProcSet = pikepdf.Array()
            elif damage == "original":
                a.Contents[1] = pdf.make_stream(b"")
            elif damage == "suffix":
                a.Contents[-1] = pdf.make_stream(b"Q")
            else:
                del pdf.pages[1]
            out = io.BytesIO()
            pdf.save(out, compress_streams=False)
            return out.getvalue(), expected

    monkeypatch.setattr(QpdfDocument, "write_pages", corrupt)
    with pytest.raises(p.OverlayFailedError):
        p.EditSession(document(b"1 1 2 2 re f", two=True)).add(mark()).apply()


@pytest.mark.parametrize(
    "wrong",
    [
        b"100 100 2 2 re f",
        b"14 13 14 14 re f",
        b"0 0 15 15 re W n 13 13 14 14 re f",
    ],
)
def test_mark_is_verified_independently_of_the_backend_receipt(monkeypatch, wrong):
    write = QpdfDocument.write_pages

    def displaced(self, additions):
        return write(self, {0: (wrong,)})

    monkeypatch.setattr(QpdfDocument, "write_pages", displaced)
    with pytest.raises(p.OverlayFailedError, match="paths"):
        p.EditSession(document()).add(mark()).apply()


def test_encryption_and_limits():
    from synthetic.encryption import encrypt

    data = document(b"1 1 2 2 re f")
    encrypted = encrypt(data, user="secret", owner="owner")
    with pytest.raises(p.OverlayFailedError, match="encrypted"):
        p.EditSession(encrypted, password="secret").add(mark()).apply()
    with pytest.raises(p.LimitExceededError):
        p.EditSession(data).add(mark()).apply(limits=p.Limits(max_items_per_page=1))


def test_cmyk_and_non_square_fill():
    op = p.PlaceMark(
        0, p.Rect(10, 10, 50, 30), p.MarkKind.FILL, colour=p.DeviceColour((0.0, 0.0, 0.0, 1.0))
    )
    data = p.EditSession(document()).add(op).apply().data
    with p.open(data) as doc:
        (path,) = p.paths(doc, 0)
        assert path.subpaths[0].rect == p.Rect(13, 13, 47, 27)
    with pikepdf.open(io.BytesIO(data)) as pdf:
        assert b"0 0 0 1 k" in pdf.pages[0].Contents[-1].read_bytes()


def test_annotations_are_after_page_marks():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            b" /Annots [8 0 R] >>",
            8: b"<< /Subtype /Stamp /Rect [20 20 30 30] /AP << /N 9 0 R >> >>",
            9: stream(b"0 0 10 10 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"),
        },
        1,
    )
    result = p.EditSession(data).add(mark()).apply()
    with p.open(result.data) as doc:
        page, stamp = p.paths(doc, 0)
        assert page.ref.annotation is None
        assert stamp.ref.annotation.annotation_index == 0
        assert stamp.subpaths[0].rect == p.Rect(20, 20, 30, 30)


def _single(content):
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
            b" /CropBox [10 10 100 100] /Contents 4 0 R /Resources << >> >>",
            4: content,
        },
        1,
    )


def test_whole_mark_must_fit_the_crop_box():
    data = _single(stream(b""))
    with pytest.raises(p.OverlayFailedError, match="visible box"):
        p.EditSession(data).add(mark(box=p.Rect(9, 10, 30, 30))).apply()


def test_unreadable_stream():
    data = _single(stream(b"q", b"/Filter /NoSuchFilter"))
    with pytest.raises(p.OverlayFailedError, match="uncertain"):
        p.EditSession(data).add(mark()).apply()


def test_stored_bytes_of_single_stream():
    import zlib

    encoded = zlib.compress(b"q 0 0 10 10 re f Q", level=1)
    data = _single(stream(encoded, b"/Filter /FlateDecode"))
    result = p.EditSession(data).add(mark()).apply()
    with pikepdf.open(io.BytesIO(result.data)) as pdf:
        _, original, _ = pdf.pages[0].Contents
        assert original.read_raw_bytes() == encoded
        assert original.Filter == pikepdf.Name.FlateDecode


def _art(*parts):
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /OCProperties << /OCGs [6 0 R]"
        b" /D << /BaseState /ON /OFF [6 0 R] >> >> >>",
        2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
        b" /Resources << /XObject << /Im 5 0 R >> /Properties << /Test 6 0 R >>"
        b" /ExtGState << /Zero << /ca 0 >> >> >> /Contents [%s] >>"
        % b" ".join(b"%d 0 R" % n for n in range(7, 7 + len(parts))),
        5: stream(
            b"\0",
            b"/Type /XObject /Subtype /Image /Width 1 /Height 1"
            b" /ColorSpace /DeviceGray /BitsPerComponent 8",
        ),
        6: b"<< /Type /OCG /Name (test) >>",
        **{i: stream(part) for i, part in enumerate(parts, 7)},
    }
    return build(objects, 1)


def _black(data, box):
    with p.open(data) as doc:
        bitmap = doc.pages[0].render(region=box)
        return sum(
            bitmap.data[row * bitmap.row_length : row * bitmap.row_length + bitmap.width].count(0)
            for row in range(bitmap.height)
        )


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("bound", [False, True])
def test_inline_data_cannot_hide_a_restore(split, bound):
    start = b"2 0 0 2 0 0 cm " + (b"BI /W 8 /H 1 " if bound else b"") + b"ID"
    end = b"Q EI q 10 0 0 10 50 50 cm /Im Do Q"
    data = _art(start, end) if split else _art(start + b" " + end)
    # The 10 by 10 image is doubled by the original CTM.
    area = p.Rect(100, 100, 120, 120)
    assert _black(data, area) == 400
    session = p.EditSession(data).add(mark())
    if not bound:
        with pytest.raises(p.OverlayFailedError, match="uncertain"):
            session.apply()
    else:
        copy = session.apply().data
        assert _black(copy, area) == 400
        assert _black(copy, BOX) == 14 * 14


@pytest.mark.parametrize(
    "part",
    [
        b"/OC /Test BDC",
        b"/Span BMC",
        b"EMC",
        b"BT",
        b"ET",
        b"BX",
        b"EX",
        b"1 BMC EMC",
        b"/OC 2 BDC EMC",
        b"/Tag BDC EMC",
        b"BT BT ET ET",
        b"1 BT ET",
        b"BX 1 EX",
        b"/Tag BMC 1 EMC",
    ],
)
def test_refuse_uncertain_context(part):
    with pytest.raises(p.OverlayFailedError, match="uncertain"):
        p.EditSession(_art(part)).add(mark()).apply()


@pytest.mark.parametrize(
    "parts",
    [
        (b"/OC /Test BDC EMC",),
        (b"/OC /Test BDC /Span BMC", b"EMC EMC"),
        (b"/Span << /Lang (en) >> BDC BT", b"ET EMC BX EX"),
    ],
)
def test_closed_context_leaves_the_mark_visible(parts):
    data = p.EditSession(_art(*parts)).add(mark()).apply().data
    assert _black(data, BOX) == 14 * 14


@pytest.mark.parametrize("fault", ["white", "transparent", "swapped", "dash"])
def test_verify_the_ordered_paint_independently_of_the_writer(monkeypatch, fault):
    write = QpdfDocument.write_pages

    def changed(self, additions):
        operators = b"".join(additions[0])
        if fault == "white":
            wrong = operators.replace(b"q 0 g", b"q 1 g")
        elif fault == "transparent":
            wrong = operators.replace(b"q 0 g", b"q /Zero gs 0 g")
        elif fault == "dash":
            wrong = operators.replace(b"q 0 G", b"q [2 3] 0 d 0 G")
        else:
            first, second = operators.splitlines(keepends=True)
            wrong = second + first
        assert wrong != operators
        return write(self, {0: (wrong,)})

    monkeypatch.setattr(QpdfDocument, "write_pages", changed)
    session = p.EditSession(_art(b"")).add(mark(kind="CROSS" if fault == "dash" else "FILL"))
    if fault == "swapped":
        session.add(p.PlaceMark(0, BOX, p.MarkKind.FILL, colour=p.DeviceColour((1.0, 0.0, 0.0))))
    with pytest.raises(p.OverlayFailedError):
        session.apply()


def test_same_box_order_and_device_colours():
    red = p.PlaceMark(0, BOX, p.MarkKind.FILL, colour=p.DeviceColour((1.0, 0.0, 0.0)))
    data = p.EditSession(_art(b"")).add(mark()).add(red).apply().data
    with p.open(data) as doc:
        black, colour = p.paths(doc, 0)
        assert black.fill_colour == p.DisplayColour(0, 0, 0, 255)
        assert colour.fill_colour == p.DisplayColour(255, 0, 0, 255)


@pytest.mark.parametrize("entry,value", [("/CropBox", [50, 50, 180, 180]), ("/Rotate", 90)])
def test_saved_page_geometry(monkeypatch, entry, value):
    write = QpdfDocument.write_pages

    def changed(self, additions):
        data, expected = write(self, additions)
        with pikepdf.open(io.BytesIO(data), inherit_page_attributes=False) as pdf:
            pdf.pages[0].obj[entry] = value
            out = io.BytesIO()
            pdf.save(
                out, compress_streams=False, stream_decode_level=pikepdf.StreamDecodeLevel.none
            )
            return out.getvalue(), expected

    monkeypatch.setattr(QpdfDocument, "write_pages", changed)
    with pytest.raises(p.OverlayFailedError):
        p.EditSession(_art(b"")).add(mark()).apply()


@pytest.mark.parametrize(
    "kind,fault",
    [
        ("CROSS", "unknown"),
        ("FILL", "unknown"),
        ("CROSS", "alpha"),
        ("FILL", "alpha"),
        ("CROSS", "dash"),
    ],
)
def test_verify_read_paint(monkeypatch, kind, fault):
    from dataclasses import replace

    from pdfacts import overlay

    def changed(doc, index):
        found = p.paths(doc, index)
        if not found:
            return found
        (path,) = found
        if fault == "dash":
            return (replace(path, dash=p.Dash((2.0, 3.0), 0.0)),)
        colour = {
            "unknown": p.Unknown(p.UnknownReason.UNREADABLE, "test"),
            "alpha": p.DisplayColour(0, 0, 0, 0),
        }[fault]
        field = "fill_colour" if kind == "FILL" else "stroke_colour"
        return (replace(path, **{field: colour}),)

    monkeypatch.setattr(overlay, "paths", changed)
    with pytest.raises(p.OverlayFailedError, match="paths"):
        p.EditSession(document()).add(mark(kind=kind)).apply()


@pytest.mark.parametrize("wrong", [b"14 13 14 14 re f", b"0 0 15 15 re W n 13 13 14 14 re f"])
def test_verify_read_geometry_after_correct_save(monkeypatch, wrong):
    from pdfacts import overlay

    def misread(doc, index):
        if not p.paths(doc, index):
            return ()
        with p.open(document(wrong)) as other:
            return p.paths(other, index)

    monkeypatch.setattr(overlay, "paths", misread)
    with pytest.raises(p.OverlayFailedError, match="paths"):
        p.EditSession(document()).add(mark()).apply()


@pytest.mark.parametrize(
    "parts",
    [
        (b"0 0 5 5 re W",),
        (b"0 0 5 5 re W*",),
        (b"q 0 0 5 5 re W Q",),
        (b"BX 0 0 5 5 re W EX",),
        (b"q 0 0 5 5 re W", b"Q"),
        (b"0 0 5 5 re W W* n",),
    ],
)
def test_pending_clip_refused_before_save(parts, monkeypatch):
    from pdfacts.backends import qpdf

    def unexpected_save(*args):
        pytest.fail("saved a page with an unresolved clip")

    monkeypatch.setattr(qpdf, "_write_preserving_streams", unexpected_save)
    with pytest.raises(p.OverlayFailedError, match="clip"):
        p.EditSession(document(*parts)).add(mark()).apply()


@pytest.mark.parametrize("clip", [b"W", b"W*"])
@pytest.mark.parametrize("end", b"n S s f F f* B B* b b*".split())
def test_completed_clip_across_streams(clip, end):
    original = document(b"0 0 5 5 re " + clip, end)
    written = p.EditSession(original).add(mark()).apply().data
    # The inset solid rectangle covers the entire 10 by 10 inner region.
    assert _black(written, p.Rect(15, 15, 25, 25)) == 100


@pytest.mark.parametrize("kind", ["FILL", "CHECK"])
def test_faulty_mark_plan(monkeypatch, kind):
    from pdfacts import overlay

    emit = overlay._operators
    monkeypatch.setattr(overlay, "_operators", lambda op: b"q 1 g Q " + emit(op))
    with pytest.raises(p.OverlayFailedError):
        p.EditSession(document()).add(mark(kind=kind)).apply()


def test_repeated_operation_slots_are_distinct():
    from pdfacts.overlay.slots import Slot

    op = mark()
    first, second = Slot(0, op), Slot(1, op)
    assert first.source is second.source is op
    assert first.index == 0 and second.index == 1
    assert len({first, second}) == 2


def test_reversed_batch_of_the_same_operation():
    from pdfacts.overlay.slots import Slot, checked_bindings

    op = mark()
    operations = (op, op)
    slots = tuple(Slot(i, item) for i, item in enumerate(operations))
    pairs = tuple((slot, slot.index) for slot in slots)
    with pytest.raises(p.OverlayFailedError, match="binding order"):
        checked_bindings(slots, pairs[::-1], operations)
    checked = checked_bindings(slots, pairs, operations)
    assert (checked[slots[0]], checked[slots[1]]) == (0, 1)
