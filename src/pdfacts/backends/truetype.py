"""Read a caller's static TrueType program. No font discovery or PDF objects."""

from __future__ import annotations

import io
import math
import re
from struct import unpack_from

from pdfacts.backends.protocols import EmbeddedFont, EngineFailure, FailureKind


def read_font(program: bytes, characters: str) -> EmbeddedFont:
    """Only plain metrics, character codes and the original bytes leave here."""
    try:
        from fontTools.ttLib import TTFont
        from fontTools.ttLib.sfnt import calcChecksum
    except ImportError:
        raise EngineFailure(
            FailureKind.OTHER, "install pdfacts[fonts] for TrueType filling"
        ) from None
    if not program.startswith(b"\x00\x01\x00\x00") or calcChecksum(program) != 0xB1B0AFBA:
        raise EngineFailure(FailureKind.FORMAT, "invalid static TrueType program or checksum")
    try:
        with TTFont(io.BytesIO(program), lazy=True, checkChecksums=2) as font:
            return _read(font, program, characters)
    except (MemoryError, EngineFailure):
        raise
    except Exception:
        # A parser exception can quote private bytes or names from the program.
        raise EngineFailure(FailureKind.FORMAT, "cannot read the TrueType program") from None


def _outline(glyf, name: str):
    """Bound compound expansion before asking for the actual outline points."""
    pending = [(name, 0)]
    points = components = 0
    while pending:
        part, depth = pending.pop()
        glyph = glyf[part]
        if glyph.isComposite():
            components += len(glyph.components)
            if depth >= 8 or components > 64:
                raise EngineFailure(FailureKind.FORMAT, "excessive composite glyph")
            pending.extend((c.glyphName, depth + 1) for c in glyph.components)
        elif glyph.numberOfContours:
            points += len(glyph.coordinates)
            if points > 65536:
                raise EngineFailure(FailureKind.FORMAT, "excessive glyph outline")
    if points == 0:
        return None
    coordinates, _, _ = glyf[name].getCoordinates(glyf)
    return coordinates.calcBounds()


def _check_ranges(data: bytes) -> None:
    """Bound cmap expansion before fontTools materialises any mappings.

    A short range entry can otherwise stand for a very large number of
    character codes. Leave the actual code-to-glyph decoding to fontTools.
    """
    bad = "unsupported or excessive TrueType character map"
    count = unpack_from(">H", data, 2)[0]
    if not 1 <= count <= 32:
        raise EngineFailure(FailureKind.FORMAT, bad)
    remaining = 262144
    offsets = {unpack_from(">I", data, 8 + i * 8)[0] for i in range(count)}
    for pos in offsets:
        kind = unpack_from(">H", data, pos)[0]
        if kind in (0, 6):
            remaining -= 256 if kind == 0 else unpack_from(">H", data, pos + 8)[0]
        elif kind == 4:
            segments = unpack_from(">H", data, pos + 6)[0] // 2
            for i in range(segments):
                last = unpack_from(">H", data, pos + 14 + i * 2)[0]
                first = unpack_from(">H", data, pos + 16 + (segments + i) * 2)[0]
                if last < first:
                    raise EngineFailure(FailureKind.FORMAT, bad)
                remaining -= last - first + 1
        elif kind == 12:
            groups = unpack_from(">I", data, pos + 12)[0]
            if groups > 65536:
                raise EngineFailure(FailureKind.FORMAT, bad)
            for i in range(groups):
                first, last = unpack_from(">II", data, pos + 16 + i * 12)
                if not first <= last <= 0x10FFFF:
                    raise EngineFailure(FailureKind.FORMAT, bad)
                remaining -= last - first + 1
        else:
            raise EngineFailure(FailureKind.FORMAT, bad)
        if remaining < 0:
            raise EngineFailure(FailureKind.FORMAT, bad)


def _read(font, program: bytes, characters: str) -> EmbeddedFont:
    if "glyf" not in font or any(
        tag in font for tag in ("fvar", "gvar", "CFF ", "CFF2", "COLR", "SVG ", "sbix", "CBDT")
    ):
        raise EngineFailure(FailureKind.FORMAT, "expected a static monochrome TrueType font")
    _check_ranges(font.getTableData("cmap"))
    os2 = font["OS/2"]
    # Installable or editable. A no-subsetting bit is compatible with the
    # whole, unmodified program. Refuse preview-only, bitmap-only and reserved bits.
    if os2.fsType not in (0, 8, 0x100, 0x108):
        raise EngineFailure(FailureKind.FORMAT, "font embedding permissions do not allow this edit")
    head, hhea = font["head"], font["hhea"]
    name = font["name"].getDebugName(6)
    if not name or not re.fullmatch(r"[a-zA-Z0-9._-]{1,63}", name):
        raise EngineFailure(FailureKind.FORMAT, "unsupported PostScript font name")
    if not 16 <= head.unitsPerEm <= 16384 or not 1 <= os2.usWeightClass <= 1000:
        raise EngineFailure(FailureKind.FORMAT, "invalid font metrics")
    scale = 1000 / head.unitsPerEm
    bbox = (
        math.floor(head.xMin * scale),
        math.floor(head.yMin * scale),
        math.ceil(head.xMax * scale),
        math.ceil(head.yMax * scale),
    )
    if bbox[2] <= bbox[0] or bbox[3] <= bbox[1] or not hhea.descent <= 0 < hhea.ascent:
        raise EngineFailure(FailureKind.FORMAT, "invalid font bounds")
    cmap = font.getBestCmap()
    if not cmap:
        raise EngineFailure(FailureKind.FORMAT, "missing Unicode character map")
    glyf = font["glyf"]
    ids, widths = [], []
    overhang = 0
    for char in characters:
        glyph = cmap.get(ord(char))
        if not glyph or not 0 < font.getGlyphID(glyph) < font["maxp"].numGlyphs:
            raise EngineFailure(FailureKind.FORMAT, "a requested glyph is missing")
        advance, bearing = font["hmtx"][glyph]
        width = round(advance * scale)
        if width <= 0:
            raise EngineFailure(FailureKind.FORMAT, "nonpositive glyph advance")
        bounds = _outline(glyf, glyph)
        if bounds is None:
            if char != " ":
                raise EngineFailure(FailureKind.FORMAT, "empty glyph outline")
        else:
            x0, y0, x1, y1 = bounds
            if not head.xMin <= x0 < x1 <= head.xMax or not head.yMin <= y0 < y1 <= head.yMax:
                raise EngineFailure(FailureKind.FORMAT, "unusable glyph bounds")
            overhang = max(overhang, -bearing, bearing + x1 - x0 - advance)
        ids.append(font.getGlyphID(glyph))
        widths.append(width)
    cap = getattr(os2, "sCapHeight", 0)
    if cap <= 0 and ord("H") in cmap:
        bounds = _outline(glyf, cmap[ord("H")])
        if bounds:
            cap = bounds[3]
    if cap <= 0:
        raise EngineFailure(FailureKind.FORMAT, "unavailable font cap height")
    return EmbeddedFont(
        program,
        name,
        characters,
        tuple(ids),
        tuple(widths),
        bbox,
        math.ceil(hhea.ascent * scale),
        math.floor(hhea.descent * scale),
        round(cap * scale),
        font["post"].italicAngle,
        os2.usWeightClass,
        math.ceil(overhang * scale),
    )
