"""Check the complete PNG stream before Pillow supplies placement samples."""

import zlib
from collections.abc import Callable, Iterator
from struct import unpack

from pdfacts.core.errors import OverlayFailedError

# PNG Adam7 starting column, starting row and strides for each reduced image.
_ADAM7 = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)
_DEPTHS = {0: (1, 2, 4, 8), 2: (8,), 3: (1, 2, 4, 8), 4: (8,), 6: (8,)}
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _require(ok: bool) -> None:
    if not ok:
        raise OverlayFailedError(detail="inconsistent or incomplete PNG")


def _chunks(data: bytes, deadline: Callable[[], None]) -> Iterator[tuple[bytes, memoryview]]:
    pos = 8
    while pos < len(data):
        deadline()
        _require(pos + 12 <= len(data))
        size, kind = unpack(">I4s", data[pos : pos + 8])
        end = pos + 8 + size
        _require(end + 4 <= len(data) and kind.isalpha() and kind[2:3].isupper())
        crc = zlib.crc32(memoryview(data)[pos + 4 : end])
        _require(crc == int.from_bytes(data[end : end + 4], "big"))
        yield kind, memoryview(data)[pos + 8 : end]
        pos = end + 4


def _scanlines(w: int, h: int, bits: int, interlace: int) -> int:
    total = 0
    for x, y, dx, dy in _ADAM7 if interlace else ((0, 0, 1, 1),):
        if w > x and h > y:
            columns = (w - x + dx - 1) // dx
            rows = (h - y + dy - 1) // dy
            # One filter byte per row. Padding ends at each row boundary.
            total += rows * (1 + (columns * bits + 7) // 8)
    return total


def check_png(data: bytes, size: tuple[int, int], deadline: Callable[[], None]) -> int | None:
    """Check CRCs and bounded IDAT output. Return the grey key in 8-bit units."""
    chunks = _chunks(data, deadline)
    first, header = next(chunks, (b"", b""))
    _require(first == b"IHDR" and len(header) == 13)
    w, h, depth, kind, compression, filtering, interlace = unpack(">IIBBBBB", header)
    if depth == 16:
        raise OverlayFailedError(detail="16-bit PNG")
    _require(
        (w, h) == size
        and depth in _DEPTHS.get(kind, ())
        and compression == filtering == 0
        and interlace in (0, 1)
    )
    remaining = _scanlines(w, h, depth * _CHANNELS[kind], interlace)
    decoder = zlib.decompressobj()
    grey_key = None
    palette = 0
    seen = set()
    previous = first
    for tag, body in chunks:
        if tag in (b"acTL", b"fcTL", b"fdAT"):
            raise OverlayFailedError(detail="APNG is not supported")
        if tag == b"IDAT":
            _require(b"IDAT" not in seen or previous == tag)
            _require(kind != 3 or palette > 0)
            for start in range(0, len(body), 65536):
                block = body[start : start + 65536]
                while block:
                    deadline()
                    output = decoder.decompress(block, min(65536, remaining + 1))
                    remaining -= len(output)
                    _require(remaining >= 0 and not decoder.unused_data)
                    block = decoder.unconsumed_tail
        elif tag == b"IEND":
            _require(not body and decoder.eof and remaining == 0 and next(chunks, None) is None)
            return grey_key
        elif tag == b"PLTE":
            _require(
                not palette
                and kind not in (0, 4)
                and not seen.intersection({b"IDAT", b"tRNS", b"bKGD"})
            )
            palette = len(body) // 3
            _require(len(body) % 3 == 0 and 1 <= palette <= min(256, 1 << depth))
        elif tag == b"tRNS":
            _require(tag not in seen and b"IDAT" not in seen)
            _require(
                (kind == 0 and len(body) == 2 and int.from_bytes(body, "big") < 1 << depth)
                or (kind == 2 and len(body) == 6 and max(unpack(">HHH", body)) <= 255)
                or (kind == 3 and 0 < len(body) <= palette)
            )
            if kind == 0:
                grey_key = int.from_bytes(body, "big") * (255 // ((1 << depth) - 1))
        else:
            _require(tag[:1].islower())
            if tag in (b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB"):
                _require(not palette and b"IDAT" not in seen)
            if tag in (b"bKGD", b"hIST", b"pHYs", b"sPLT"):
                _require(b"IDAT" not in seen)
            if tag == b"hIST" or (tag == b"bKGD" and kind == 3):
                _require(palette > 0)
        if tag in (b"IDAT", b"tRNS", b"bKGD"):
            seen.add(tag)
        previous = tag
    raise OverlayFailedError(detail="missing PNG IEND")
