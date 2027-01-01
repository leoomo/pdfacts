"""Synthetic page and pixel constructions for #705."""

import io
import zlib
from dataclasses import replace

import pikepdf
import pytest
from PIL import Image

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream

BOX = p.Rect(10, 20, 70, 50)


def document(rotation=0):
    page = b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R /Rotate %d >>" % rotation
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] /MediaBox [0 0 200 200] "
            b"/Resources << /XObject 6 0 R /ExtGState << /Invisible << /ca 0 >> >> >> >>",
            3: page,
            4: page,
            5: stream(b"/PdfactsIm1 Do"),
            6: b"<< /PdfactsIm1 7 0 R >>",
            7: stream(
                b"\x80",
                b"/Type /XObject /Subtype /Image /ColorSpace /DeviceGray /Width 1 /Height 1 "
                b"/BitsPerComponent 8",
            ),
        },
        1,
    )


def picture(mode="RGB", fmt="PNG"):
    image = Image.new(mode, (3, 2))
    if mode == "P":
        image.putpalette([10, 20, 30, 40, 50, 60])
        image.putdata([0, 1] * 3)
        image.info["transparency"] = 1
    elif mode == "LA":
        image.putdata([(50, 0), (60, 170)] * 3)
    elif mode == "RGB":
        image.putdata([(10, 20, 30), (40, 50, 60)] * 3)
    out = io.BytesIO()
    image.save(out, fmt)
    return out.getvalue()


@pytest.mark.parametrize(
    "mode,fmt,rotation",
    [
        ("RGB", "PNG", 0),
        ("LA", "PNG", 90),
        ("P", "PNG", 180),
        ("RGB", "JPEG", 270),
        ("L", "JPEG", 0),
    ],
)
def test_image(mode, fmt, rotation):
    data = picture(mode, fmt)
    op = p.PlaceImage(0, BOX, data)
    mark = p.PlaceMark(0, BOX, p.MarkKind.CROSS)
    result = p.EditSession(document(rotation)).add(op).add(mark).add(op).apply().data
    with p.open(result) as doc:
        old, a, b = p.images(doc, 0)
        assert old.pixel_width == 1
        assert [a.ref.drawing_index, p.paths(doc, 0)[0].ref.drawing_index, b.ref.drawing_index] == [
            1,
            2,
            3,
        ]
        for placed in (a, b):
            assert placed.corners == p.Quad(
                p.Point(10, 20), p.Point(70, 20), p.Point(70, 50), p.Point(10, 50)
            )
            assert (placed.pixel_width, placed.pixel_height) == (3, 2)
            assert placed.colour_space == (
                p.ColourSpace.DEVICE_GRAY if mode.startswith("L") else p.ColourSpace.DEVICE_RGB
            )
    with pikepdf.open(io.BytesIO(result), inherit_page_attributes=False) as pdf:
        assert "/Resources" not in pdf.pages[1].obj
        for name in ("/PdfactsIm2", "/PdfactsIm3"):
            obj = pdf.pages[0].Resources.XObject[name]
            if fmt == "JPEG":
                assert obj.Filter == pikepdf.Name.DCTDecode and obj.read_raw_bytes() == data
            else:
                assert obj.Filter == pikepdf.Name.FlateDecode
                assert (
                    obj.read_bytes()
                    == (bytes([50, 60]) if mode == "LA" else bytes([10, 20, 30, 40, 50, 60])) * 3
                )
            if mode in ("LA", "P"):
                assert (
                    obj.SMask.read_bytes()
                    == (bytes([0, 170]) if mode == "LA" else bytes([255, 0])) * 3
                )
            else:
                assert "/SMask" not in obj


@pytest.mark.parametrize(
    "mode,fmt", [("CMYK", "JPEG"), ("I;16", "PNG"), ("RGB", "GIF"), ("RGBA", "PNG")]
)
def test_refused(mode, fmt):
    with pytest.raises(p.OverlayFailedError):
        p.EditSession(document()).add(p.PlaceImage(0, BOX, picture(mode, fmt))).apply()


def test_large_header():
    data = bytearray(picture())
    data[16:24] = (10000).to_bytes(4, "big") + (4001).to_bytes(4, "big")
    data[29:33] = zlib.crc32(data[12:29]).to_bytes(4, "big")
    with pytest.raises(p.OverlayFailedError, match="pixel"):
        p.EditSession(document()).add(p.PlaceImage(0, BOX, bytes(data))).apply()


def test_bomb(monkeypatch):
    data = picture()
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 5)
    with pytest.raises(p.OverlayFailedError):
        p.EditSession(document()).add(p.PlaceImage(0, BOX, data)).apply()


def test_session():
    op = p.PlaceImage(0, BOX, picture())
    with pytest.raises(p.OverlayFailedError):
        p.EditSession(document()).add(op).add(p.Rewrite()).apply()
    with pytest.raises(p.OverlayFailedError):
        p.EditSession(document()).add(replace(op, rect=p.Rect(-1, 0, 1, 1))).apply()


@pytest.mark.parametrize(
    "change", ["matrix", "name", "opacity", "pixels", "alpha", "decode", "mask_decode"]
)
def test_independent_plan(monkeypatch, change):
    write = QpdfDocument.write_pages

    def corrupt(self, additions):
        plan = additions[0]
        if change in ("matrix", "name", "opacity"):
            op = plan.operators
            wrong = {
                "matrix": op.replace(b"60 0", b"61 0"),
                "name": op.replace(b"Im2", b"Im1"),
                "opacity": b"/Invisible gs " + op,
            }[change]
            assert wrong != op
            additions[0] = replace(plan, operators=wrong)
        elif change in ("pixels", "alpha"):
            (img,) = plan.images
            additions[0] = replace(
                plan, images=(replace(img, **{change: zlib.compress(bytes(6))}),)
            )
        return write(self, additions)

    if change.endswith("decode"):
        from pdfacts.backends import qpdf

        install = qpdf._install_images

        def inverted(pdf, resources, images):
            install(pdf, resources, images)
            image = resources.XObject.PdfactsIm2
            target = image.SMask if change == "mask_decode" else image
            target.Decode = pikepdf.Array([1, 0])

        monkeypatch.setattr(qpdf, "_install_images", inverted)
    else:
        monkeypatch.setattr(QpdfDocument, "write_pages", corrupt)
    reason = "ordered overlay plan" if change in ("matrix", "name", "opacity") else "soft mask"
    with pytest.raises(p.OverlayFailedError, match=reason):
        p.EditSession(document()).add(p.PlaceImage(0, BOX, picture("LA"))).apply()


def test_images_on_two_pages():
    op = p.PlaceImage(0, BOX, picture())
    result = p.EditSession(document()).add(op).add(replace(op, page_index=1)).apply()
    with p.open(result.data) as doc:
        for index in (0, 1):
            old, new = p.images(doc, index)
            assert old.pixel_width == 1 and new.corners.bounds == BOX


def test_byte_limit():
    with pytest.raises(p.OverlayFailedError, match="32 MiB"):
        p.EditSession(document()).add(p.PlaceImage(0, BOX, bytes(32 * 1024 * 1024 + 1))).apply()


@pytest.mark.parametrize("data", [b"", picture()[:36], picture("RGB", "JPEG")[:-10]])
def test_bad_stream(data):
    with pytest.raises(p.OverlayFailedError):
        p.EditSession(document()).add(p.PlaceImage(0, BOX, data)).apply()


def test_deadline_after_decode(monkeypatch):
    from PIL import PngImagePlugin

    from pdfacts.overlay.image import prepare

    data = picture()
    loaded = False
    load = PngImagePlugin.PngImageFile.load

    def track(self, *args, **kwargs):
        nonlocal loaded
        result = load(self, *args, **kwargs)
        loaded = True
        return result

    class Expired(Exception):
        pass

    seen = []

    def deadline():
        seen.append(loaded)
        if loaded:
            raise Expired

    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", track)
    with pytest.raises(Expired):
        prepare(data, "/PdfactsIm1", deadline)
    assert seen[0] is False and seen[-1] is True
