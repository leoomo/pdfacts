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
