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
from test_fill_fonts import _font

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
        (plan,) = additions[0]
        if change in ("matrix", "name", "opacity"):
            op = plan.operators
            wrong = {
                "matrix": op.replace(b"60 0", b"61 0"),
                "name": op.replace(b"Im2", b"Im1"),
                "opacity": b"/Invisible gs " + op,
            }[change]
            assert wrong != op
            additions[0] = (replace(plan, operators=wrong),)
        elif change in ("pixels", "alpha"):
            img = plan.image
            additions[0] = (replace(plan, image=replace(img, **{change: zlib.compress(bytes(6))})),)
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


def _chunk(kind, body):
    return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")


def _png(w, h, depth, kind, raw, *, extra=b"", interlace=0, cut=0):
    header = w.to_bytes(4, "big") + h.to_bytes(4, "big") + bytes([depth, kind, 0, 0, interlace])
    compressed = zlib.compress(raw)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + extra
        + _chunk(b"IDAT", compressed[: len(compressed) - cut])
        + _chunk(b"IEND", b"")
    )


def _place(data):
    return p.EditSession(document()).add(p.PlaceImage(0, BOX, data)).apply().data


@pytest.mark.parametrize("depth", [1, 2, 4, 8])
@pytest.mark.parametrize("clear", [False, True])
def test_grey_key(depth, clear):
    maximum = (1 << depth) - 1
    samples = [1] * 4 if clear else [0, 1, min(2, maximum), maximum]
    bits = "".join(format(v, f"0{depth}b") for v in samples)
    packed = int(bits.ljust((len(bits) + 7) // 8 * 8, "0"), 2).to_bytes((len(bits) + 7) // 8, "big")
    data = _png(4, 1, depth, 0, b"\0" + packed, extra=_chunk(b"tRNS", b"\0\1"))
    if clear:
        with pytest.raises(p.OverlayFailedError, match="transparent"):
            _place(data)
        return
    with pikepdf.open(io.BytesIO(_place(data))) as pdf:
        image = pdf.pages[0].Resources.XObject.PdfactsIm2
        assert image.read_bytes() == bytes(v * 255 // maximum for v in samples)
        assert image.SMask.read_bytes() == bytes(0 if v == 1 else 255 for v in samples)


@pytest.mark.filterwarnings("error::UserWarning")
def test_palette_alpha_table():
    palette = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255])
    table = bytes([0, 127, 255])
    data = _png(3, 1, 8, 3, b"\0\0\1\2", extra=_chunk(b"PLTE", palette) + _chunk(b"tRNS", table))
    with pikepdf.open(io.BytesIO(_place(data))) as pdf:
        image = pdf.pages[0].Resources.XObject.PdfactsIm2
        assert image.read_bytes() == palette and image.SMask.read_bytes() == table


_ROWS = b"\0" + bytes([255, 0, 0]) * 3 + b"\0" + bytes([0, 0, 255]) * 3


@pytest.mark.parametrize("h", [1, 3])
def test_wrong_row_count(h):
    with pytest.raises(p.OverlayFailedError):
        _place(_png(3, h, 8, 2, _ROWS))


@pytest.mark.parametrize("cut", [12, 16, 20])
def test_incomplete_png(cut):
    with pytest.raises(p.OverlayFailedError):
        _place(picture()[:-cut])


def test_zlib_end():
    with pytest.raises(p.OverlayFailedError):
        _place(_png(3, 2, 8, 2, _ROWS, cut=1))


def test_bad_end_crc():
    data = picture()
    with pytest.raises(p.OverlayFailedError):
        _place(data[:-1] + bytes([data[-1] ^ 1]))


def test_adam7():
    # 3x2 reduced images are (0,0), (2,0), (1,0) then the second row.
    row = b"\0\xff\0\0"
    raw = row * 3 + _ROWS[10:]
    with pikepdf.open(io.BytesIO(_place(_png(3, 2, 8, 2, raw, interlace=1)))) as pdf:
        assert pdf.pages[0].Resources.XObject.PdfactsIm2.read_bytes() == _ROWS[1:10] + _ROWS[11:]
    with pytest.raises(p.OverlayFailedError):
        _place(_png(3, 2, 8, 2, raw + row, interlace=1))


@pytest.mark.parametrize("fmt,cut", [("JPEG", 10), ("PNG", 26)])
def test_permissive_loader(monkeypatch, fmt, cut):
    from PIL import ImageFile

    monkeypatch.setattr(ImageFile, "LOAD_TRUNCATED_IMAGES", True)
    with pytest.raises(p.OverlayFailedError, match="LOAD_TRUNCATED_IMAGES"):
        _place(picture(fmt=fmt)[:-cut])
    assert ImageFile.LOAD_TRUNCATED_IMAGES


@pytest.mark.parametrize("default", [False, True])
def test_apng(default):
    out = io.BytesIO()
    red = Image.new("RGB", (3, 2), "red")
    blue = Image.new("RGB", (3, 2), "blue")
    red.save(out, "PNG", save_all=True, append_images=[blue], default_image=default)
    with pytest.raises(p.OverlayFailedError, match="APNG"):
        _place(out.getvalue())


@pytest.mark.parametrize("fault", ["swap", "invisible", "order"])
def test_faulty_image_plan(monkeypatch, fault):
    from pdfacts import overlay

    plan = overlay._plan

    def changed(*args):
        made = plan(*args)
        if fault == "swap":
            a, b = made
            return replace(a, operators=a.operators.replace(b"Im2", b"Im3")), replace(
                b, operators=b.operators.replace(b"Im3", b"Im2")
            )
        if fault == "invisible":
            return (replace(made[0], operators=b"/Invisible gs " + made[0].operators), *made[1:])
        a, b, c = made
        return b, a, c

    monkeypatch.setattr(overlay, "_plan", changed)
    session = p.EditSession(document())
    for colour, x in [("red", 10), ("blue", 100)]:
        out = io.BytesIO()
        Image.new("RGB", (3, 2), colour).save(out, "PNG")
        session.add(p.PlaceImage(0, p.Rect(x, 20, x + 60, 50), out.getvalue()))
        if fault == "order" and x == 10:
            session.add(p.PlaceMark(0, BOX, p.MarkKind.CHECK))
    with pytest.raises(p.OverlayFailedError):
        session.apply()


def test_lazy_pillow():
    import subprocess
    import sys

    subprocess.run(
        [sys.executable, "-c", "import pdfacts, sys; assert 'PIL' not in sys.modules"], check=True
    )


def test_split_data_and_chunk_order():
    data = _png(3, 2, 8, 2, _ROWS)
    body = zlib.compress(_ROWS)
    first, second = _chunk(b"IDAT", body[:4]), _chunk(b"IDAT", body[4:])

    def split(middle):
        return data.replace(_chunk(b"IDAT", body), first + middle + second)

    _place(split(b""))
    for bad in (
        split(_chunk(b"tEXt", b"key\0value")),
        split(_chunk(b"tRNS", bytes(6))),
        data + _chunk(b"IEND", b""),
        data.replace(_chunk(b"IDAT", body), _chunk(b"IDAT", body + body)),
    ):
        with pytest.raises(p.OverlayFailedError):
            _place(bad)


def test_invalid_grey_key():
    with pytest.raises(p.OverlayFailedError):
        _place(_png(4, 1, 2, 0, b"\0\x1b", extra=_chunk(b"tRNS", b"\0\4")))


def test_multi_block_inflate():
    out = io.BytesIO()
    Image.new("RGB", (256, 128), "red").save(out, "PNG")
    with pikepdf.open(io.BytesIO(_place(out.getvalue()))) as pdf:
        assert (
            pdf.pages[0].Resources.XObject.PdfactsIm2.read_bytes() == bytes([255, 0, 0]) * 256 * 128
        )


def _sandwich():
    session = p.EditSession(document())
    for colour, x in [("red", 10), ("blue", 90)]:
        out = io.BytesIO()
        Image.new("RGB", (3, 2), colour).save(out, "PNG")
        session.add(p.PlaceImage(0, p.Rect(x, 20, x + 60, 50), out.getvalue()))
        if x == 10:
            session.add(p.PlaceMark(0, BOX, p.MarkKind.FILL))
    return session


def test_in_place_planner_sort(monkeypatch):
    from pdfacts import overlay

    plan = overlay._plan

    def sorted_plan(items, *args):
        items.sort(key=lambda slot: isinstance(slot.source, p.PlaceImage))
        return plan(items, *args)

    monkeypatch.setattr(overlay, "_plan", sorted_plan)
    with pytest.raises(p.OverlayFailedError, match="ordered overlay plan"):
        _sandwich().apply()


def test_binding_cannot_reorder_placements(monkeypatch):
    from pdfacts import overlay

    bind = overlay._bind_images

    def sorted_binding(items, *args):
        items.sort(key=lambda slot: isinstance(slot.source, p.PlaceImage))
        return bind(items, *args)

    monkeypatch.setattr(overlay, "_bind_images", sorted_binding)
    with p.open(_sandwich().apply().data) as doc:
        red, blue = p.images(doc, 0)[1:]
        (fill,) = p.paths(doc, 0)
        assert red.ref.drawing_index < fill.ref.drawing_index < blue.ref.drawing_index


@pytest.mark.parametrize("fault", ["swap", "invisible", "order", "extra", "colour"])
def test_writer_accessor_is_not_the_verifier(monkeypatch, fault):
    from pdfacts.backends import qpdf

    emit = qpdf._page_commands

    def changed(plan, names):
        data = emit(plan, names)
        first, mark, last = data.splitlines(keepends=True)
        wrong = {
            "swap": first.replace(b"Im2", b"Im3") + mark + last.replace(b"Im3", b"Im2"),
            "invisible": first + mark + last.replace(b" cm ", b" cm /Invisible gs "),
            "order": mark + first + last,
            "extra": data + b"q Q\n",
            "colour": first + mark.replace(b"0 g", b"1 g") + last,
        }[fault]
        assert wrong != data
        return wrong

    monkeypatch.setattr(qpdf, "_page_commands", changed)
    with pytest.raises(p.OverlayFailedError, match="ordered overlay plan"):
        _sandwich().apply()


def test_binding_cannot_reverse_image_identities(monkeypatch):
    from pdfacts import overlay

    bind = overlay._bind_images

    def reversed_binding(items, *args):
        items.reverse()
        return bind(items, *args)

    monkeypatch.setattr(overlay, "_bind_images", reversed_binding)
    with pytest.raises(p.OverlayFailedError, match="binding order"):
        _sandwich().apply()


@pytest.mark.parametrize("fault", ["input", "output", "short", "copy"])
def test_image_batch_association(monkeypatch, fault):
    from pdfacts import overlay

    bind = overlay._bind_images

    def changed(items, *args):
        if fault == "input":
            return bind(items[::-1], *args)
        if fault == "copy":
            return bind([replace(item) for item in items], *args)
        result = bind(items, *args)
        return result[::-1] if fault == "output" else result[:-1]

    monkeypatch.setattr(overlay, "_bind_images", changed)
    with pytest.raises(p.OverlayFailedError, match="binding order"):
        _sandwich().apply()


def test_mapping_order_is_not_image_order(monkeypatch):
    from pdfacts import overlay

    checked = overlay.checked_bindings

    def backwards(*args):
        return dict(reversed(checked(*args).items()))

    monkeypatch.setattr(overlay, "checked_bindings", backwards)
    with pikepdf.open(io.BytesIO(_sandwich().apply().data)) as pdf:
        objects = pdf.pages[0].Resources.XObject
        assert objects.PdfactsIm2.read_bytes() == bytes([255, 0, 0]) * 6
        assert objects.PdfactsIm3.read_bytes() == bytes([0, 0, 255]) * 6


_PNG_COLOURS = ((255, 0, 0), (0, 0, 255))


def _mixed(pages, order="ITM"):
    """Synthetic batch with two images and three faces per page."""
    session = p.EditSession(document())
    font = _font()
    for i, face in enumerate(("Helvetica", "Courier")):
        out = io.BytesIO()
        Image.new("RGB", (3, 2), _PNG_COLOURS[i]).save(out, "PNG")
        for page in range(pages):
            box = p.Rect(10 + 80 * i, 20, 70 + 80 * i, 50)
            text = p.PlaceText(page, p.Point(box.x0, 100), "AB"[page ^ i], font=face, size=12)
            image = p.PlaceImage(page, box, out.getvalue())
            mark = p.PlaceMark(page, box, p.MarkKind.FILL)
            # At size 30, the 200 by 800 outline in a 1000-unit em covers
            # six by 24 units, centred on the image and the black fill.
            glyph = p.PlaceText(
                page,
                p.Point(box.x0 + 27, 23),
                "张",
                font=font,
                size=30,
                colour=p.DeviceColour((0, 1, 0)),
            )
            session.add(text)
            paints = {"I": image, "T": glyph, "M": mark}
            for kind in order:
                session.add(paints[kind])
    return session


@pytest.mark.parametrize("pages", [1, 2])
@pytest.mark.parametrize("order", ["ITM", "IMT", "TIM", "TMI", "MIT", "MTI"])
def test_mixed_placements(pages, order):
    with p.open(_mixed(pages, order).apply().data) as doc:
        for page in range(pages):
            assert "".join(g.text for g in p.glyphs(doc, page, rules=p.TextRules.V2)) == (
                "B张A张" if page else "A张B张"
            )
            assert len(p.images(doc, page)) == 3
            assert len(p.paths(doc, page)) == 2
            for x, rgb in zip((40, 120), _PNG_COLOURS, strict=True):
                expected = {"I": rgb, "T": (0, 255, 0), "M": (0, 0, 0)}[order[-1]]
                bitmap = doc.pages[page].render(region=p.Rect(x, 35, x + 1, 36), pixel_format="rgb")
                assert bitmap.data[:3] == bytes(expected)


@pytest.mark.parametrize("helper", ["_plan", "_bind_images", "plan_lines", "extra_paint"])
def test_mixed_batch_reversal(monkeypatch, helper):
    from pdfacts import overlay

    extra = helper == "extra_paint"
    if extra:
        helper = "_plan"
    original = getattr(overlay, helper)

    def backwards(*args):
        made = original(*args)
        if extra:
            return (made[0], b"/Invisible gs\n", *made[1:])
        return made[::-1]

    monkeypatch.setattr(overlay, helper, backwards)
    with pytest.raises(p.OverlayFailedError, match="ordered overlay plan|binding order"):
        _mixed(2).apply()
