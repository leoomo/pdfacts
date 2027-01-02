"""Synthetic page dictionaries, geometry and stored graphs for #745."""

import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

MEDIA = p.Rect(-10, -5, 200, 100)
CROP = p.Rect(12, 4, 190, 85)


def document(
    parent=b"",
    first=b"",
    second=b"",
    signed=False,
    ink=b"0 g",
    label=b"A",
    font=b"Courier",
    media=b"[-10 -5 200 100]",
):
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R " + (b"/Perms << >>" if signed else b"") + b" >>",
            2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox "
            + media
            + b" /Resources << /Font << /F 6 0 R >> >> "
            + parent
            + b" >>",
            3: b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R /Annots [7 0 R] "
            b"/TrimBox [1 1 199 99] /BleedBox [2 2 198 98] /ArtBox [3 3 197 97] " + first + b" >>",
            4: b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R " + second + b" >>",
            5: stream(ink + b" 10 5 20 30 re f"),
            6: b"<< /Type /Font /Subtype /Type1 /BaseFont /" + font + b" >>",
            7: b"<< /Type /Annot /Subtype /Text /Rect [20 20 25 25] /P 3 0 R /Contents ("
            + label
            + b") >>",
        },
        1,
    )


def apply(data, *ops):
    session = p.EditSession(data)
    for op in ops:
        session.add(op)
    return session.apply()


@pytest.mark.parametrize(
    "parent,turns,expected,other",
    [
        (b"", (1,), 90, 0),
        (b"/Rotate 90", (-1,), 0, 90),
        (b"", (2, 3), 90, 0),
        (b"/Rotate -90", (-2,), 90, 270),
        (b"/Rotate 450", (-3,), 180, 90),
        (b"", (1, -1), 0, 0),
    ],
)
def test_turns(parent, turns, expected, other):
    result = apply(document(parent), *(p.RotatePage(0, t) for t in turns))
    assert result.page_count == 2 and result.warnings == ()
    with p.open(result.data) as doc:
        assert doc.pages[0].geometry.rotation == expected
        assert doc.pages[1].geometry.rotation == other
        assert doc.pages[1].geometry.visible_box == MEDIA
        assert p.paths(doc, 1)[0].subpaths[0].rect == p.Rect(10, 5, 30, 35)


@pytest.mark.parametrize(
    "box", [CROP, MEDIA, p.Rect(-10, 1, 190, 100), p.Rect(1.25, 2.1, 195.55, 99)]
)
def test_crop_in_default_space(box):
    result = apply(document(b"/CropBox [20 30 55 65]"), p.CropPage(0, box), p.RotatePage(0, 1))
    with p.open(result.data) as doc:
        assert doc.pages[0].geometry.rotation == 90
        actual = doc.pages[0].geometry.visible_box
        assert (actual.x0, actual.y0, actual.x1, actual.y1) == pytest.approx(
            (box.x0, box.y0, box.x1, box.y1)
        )
        assert doc.pages[1].geometry.visible_box == p.Rect(20, 30, 55, 65)


@pytest.mark.parametrize("turns", [0, 4, -4, 9])
def test_bad_turn_count(turns):
    with pytest.raises(ValueError):
        p.RotatePage(0, turns)


def test_types_and_flat_boxes():
    for args in [(True, 1), (0, True), (0, 1.0)]:
        with pytest.raises(TypeError):
            p.RotatePage(*args)
    with pytest.raises(TypeError):
        p.CropPage(False, CROP)
    with pytest.raises(TypeError):
        p.CropPage(0, (1, 2, 3, 4))
    for box in (p.Rect(1, 2, 1, 4), p.Rect(1, 2, 4, 2)):
        with pytest.raises(ValueError):
            p.CropPage(0, box)


@pytest.mark.parametrize("rotation", [b"45", b"(90)", b"90.1"])
def test_unreadable_rotation(rotation):
    with pytest.raises(p.PageEditFailedError):
        apply(document(parent=b"/Rotate " + rotation), p.RotatePage(0, 1))


def test_invalid_requests():
    for op in (p.RotatePage(-1, 1), p.CropPage(2, CROP), p.CropPage(0, p.Rect(-11, 0, 20, 20))):
        with pytest.raises(p.PageEditFailedError):
            apply(document(), op)
    with pytest.raises(p.PageEditFailedError):
        apply(document(), p.CropPage(0, CROP), p.CropPage(0, CROP))
    with pytest.raises(p.PageEditFailedError):
        apply(document(media=b"null"), p.CropPage(0, CROP))


def test_refuse_mixed_sessions():
    ref = p.FieldRef(object_number=5, generation=0, path=None)
    for other in (
        p.Fill(ref, True),
        p.FlattenForms(),
        p.Decrypt(),
        p.Rewrite(),
        p.PlaceMark(0, CROP, p.MarkKind.FILL),
    ):
        with pytest.raises(p.PageEditFailedError):
            apply(document(), other, p.RotatePage(0, 1))


def test_signed_and_encrypted():
    with pytest.raises(p.PageEditFailedError, match="signature"):
        apply(document(signed=True), p.CropPage(0, CROP))
    data = encrypt(document(), user="secret", owner="owner")
    for password in (None, "secret"):
        with pytest.raises(p.PageEditFailedError, match="encrypted"):
            p.EditSession(data, password=password).add(p.RotatePage(0, 1)).apply()


@pytest.mark.parametrize(
    "change",
    [
        dict(first=b"/Rotate 180"),
        dict(first=b"/Rotate 90 /CropBox [0 0 100 50]"),
        dict(second=b"/Rotate 90"),
        dict(ink=b"1 g"),
        dict(label=b"B"),
        dict(font=b"Helvetica"),
    ],
)
def test_verification_refuses_substitution(monkeypatch, change):
    data = document(**{"first": b"/Rotate 90", **change})
    monkeypatch.setattr(QpdfDocument, "write_geometry", lambda *args: data)
    with pytest.raises(p.PageEditFailedError):
        apply(document(), p.RotatePage(0, 1))
