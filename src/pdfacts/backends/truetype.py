"""Read a caller's static TrueType program. No font discovery or PDF objects."""

from __future__ import annotations

import hashlib
import io
import math
import re
from dataclasses import replace
from struct import pack, unpack_from

from pdfacts.backends.protocols import EmbeddedFont, EngineFailure, FailureKind

_EMBEDDING_RIGHTS = (0, 8, 0x100, 0x108)
_UNSUPPORTED_TABLES = frozenset(
    (b"fvar", b"gvar", b"CFF ", b"CFF2", b"COLR", b"SVG ", b"sbix", b"CBDT")
)


def check_saved_program(program: bytes, *, allow_legacy: bool = False) -> None:
    """Check the envelope of an existing monochrome program kept byte for byte.

    No glyph selection, subsetting or font execution. Filling a field still
    needs read_font's separate checks on the caller's replacement program.
    """
    bad = "unverified saved TrueType program"
    numeric = program.startswith(b"\x00\x01\x00\x00")
    if len(program) < 12 or not (numeric or allow_legacy and program.startswith(b"true")):
        raise EngineFailure(FailureKind.FORMAT, bad)
    count = unpack_from(">H", program, 4)[0]
    end = 12 + count * 16
    if not 1 <= count <= 128 or end > len(program):
        raise EngineFailure(FailureKind.FORMAT, bad)
    tables = {}
    for pos in range(12, end, 16):
        tag, _, start, size = unpack_from(">4sIII", program, pos)
        if tag in tables or start % 4 or size == 0 or start + size > len(program):
            raise EngineFailure(FailureKind.FORMAT, bad)
        tables[tag] = (start, size)
    for start, size in sorted(tables.values()):
        if start < end:
            raise EngineFailure(FailureKind.FORMAT, bad)
        end = start + size
    required = {b"head", b"hhea", b"maxp", b"loca", b"glyf", b"cmap", b"hmtx", b"OS/2"}
    if not required <= tables.keys() or tables.keys() & _UNSUPPORTED_TABLES:
        raise EngineFailure(FailureKind.FORMAT, bad)
    start, size = tables[b"OS/2"]
    if size < 10 or unpack_from(">H", program, start + 8)[0] not in _EMBEDDING_RIGHTS:
        raise EngineFailure(FailureKind.FORMAT, bad)


def read_font(program: bytes, characters: str, tag: str | None = None) -> EmbeddedFont:
    """Keep the original metrics, even if only some glyphs will be embedded."""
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
            source = _read(font, program, characters)
            if tag is None:
                return source
            if font["OS/2"].fsType & 0x100:
                raise EngineFailure(FailureKind.FORMAT, "the font forbids subsetting")
            if not characters:
                # The writer emits no font for a clear.
                return source
            return _subset(font, source, tag)
    except (MemoryError, EngineFailure):
        raise
    except Exception:
        # A parser exception can quote private bytes or names from the program.
        detail = (
            "cannot read the TrueType program"
            if tag is None
            else "cannot subset the TrueType program"
        )
        raise EngineFailure(FailureKind.FORMAT, detail) from None


def _glyphs(font, characters: str) -> tuple[int, bytes]:
    """Count exactly the required glyphs and fingerprint their visible geometry.

    Flatten composite points for comparison so the new GIDs need not agree
    with the old ones. Component glyphs need no independent Unicode mapping.
    """
    cmap = font.getBestCmap()
    glyf = font["glyf"]
    needed = {cmap[ord(c)] for c in characters}
    pending = list(needed)
    while pending:
        glyph = glyf[pending.pop()]
        if glyph.isComposite():
            for component in glyph.components:
                if component.glyphName not in needed:
                    needed.add(component.glyphName)
                    pending.append(component.glyphName)
    digest = hashlib.sha256()
    for char in characters:
        name = cmap[ord(char)]
        points, ends, flags = glyf[name].getCoordinates(glyf)
        digest.update(pack(">HhII", *font["hmtx"][name], len(points), len(ends)))
        for end in ends:
            digest.update(pack(">I", end))
        for point, flag in zip(points, flags, strict=True):
            digest.update(pack(">ddB", *point, flag & 1))
    return len(needed | {".notdef"}), digest.digest()


def _metadata(font) -> tuple:
    """Snapshot rights and global metrics before the in-place reduction."""
    head = font["head"]
    notices = frozenset(
        (n.nameID, n.platformID, n.platEncID, n.langID, n.toBytes())
        for n in font["name"].names
        if n.nameID in (0, 7, 13, 14)
    )
    return (
        font["OS/2"].fsType,
        notices,
        head.unitsPerEm,
        head.xMin,
        head.yMin,
        head.xMax,
        head.yMax,
        head.created,
        head.modified,
    )


def _subset(font, source: EmbeddedFont, tag: str) -> EmbeddedFont:
    """Subset only after checking the original coverage, limits and rights."""
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.sfnt import calcChecksum

    name = tag + "+" + source.name
    if len(name) > 63:
        raise EngineFailure(FailureKind.FORMAT, "the PostScript name is too long to subset")
    metadata = _metadata(font)
    expected_count, expected_shapes = _glyphs(font, source.characters)
    # Keep outlines, hinting and notices. No shaping or layout tables can
    # select extra glyphs in the form writer's Identity-H strings.
    keep = {
        "GlyphOrder",
        "head",
        "hhea",
        "maxp",
        "OS/2",
        "hmtx",
        "cmap",
        "cvt ",
        "prep",
        "fpgm",
        "loca",
        "glyf",
        "name",
        "post",
        "gasp",
    }
    for table in font.keys():
        if table not in keep:
            del font[table]
    font.recalcTimestamp = False
    font.recalcBBoxes = False
    options = subset.Options(
        layout_closure=False,
        bidi_closure=False,
        ignore_missing_unicodes=False,
        name_legacy=True,
        name_languages=["*"],
    )
    reducer = subset.Subsetter(options=options)
    reducer.populate(unicodes=map(ord, source.characters))
    reducer.subset(font)
    for record in font["name"].names:
        if record.nameID == 6:
            record.string = name.encode(record.getEncoding())
    output = io.BytesIO()
    font.save(output)
    program = output.getvalue()
    bad = "cannot verify the TrueType subset"
    if len(program) > 16 * 1024 * 1024 or calcChecksum(program) != 0xB1B0AFBA:
        raise EngineFailure(FailureKind.FORMAT, bad)
    with TTFont(io.BytesIO(program), lazy=True, checkChecksums=2) as saved:
        _check_ranges(saved.getTableData("cmap"))
        cmap = saved.getBestCmap()
        if (
            {n.toUnicode() for n in saved["name"].names if n.nameID == 6} != {name}
            or _metadata(saved) != metadata
            or saved["maxp"].numGlyphs != expected_count
            or set(cmap) != set(map(ord, source.characters))
            or _glyphs(saved, source.characters) != (expected_count, expected_shapes)
        ):
            raise EngineFailure(FailureKind.FORMAT, bad)
        ids = tuple(saved.getGlyphID(cmap[ord(c)]) for c in source.characters)
        if not all(0 < gid < expected_count for gid in ids):
            raise EngineFailure(FailureKind.FORMAT, bad)
    return replace(source, program=program, name=name, glyph_ids=ids)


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


def _placement_ink(
    glyph, bounds, bearing: int, scale: float
) -> tuple[float, float, float, float] | None:
    """Keep both outline and origin-relative extents, without changing Fill metrics."""
    if bounds is None:
        return (0, 0, 0, 0)
    x0, y0, x1, y1 = bounds
    # A component with USE_MY_METRICS supplies the composite's phantom
    # points. Its origin cannot be proved from the composite hmtx entry.
    if glyph.isComposite() and any(c.flags & 0x0200 for c in glyph.components):
        return None
    if glyph.xMin != x0:
        return None
    # The left phantom point is xMin - lsb, not necessarily zero.
    return (min(x0, bearing) * scale, y0 * scale, max(x1, bearing + x1 - x0) * scale, y1 * scale)


def _read(font, program: bytes, characters: str) -> EmbeddedFont:
    if "glyf" not in font or any(tag.decode("ascii") in font for tag in _UNSUPPORTED_TABLES):
        raise EngineFailure(FailureKind.FORMAT, "expected a static monochrome TrueType font")
    _check_ranges(font.getTableData("cmap"))
    os2 = font["OS/2"]
    # Installable or editable. A no-subsetting bit is compatible with the
    # whole, unmodified program. Refuse preview-only, bitmap-only and reserved bits.
    if os2.fsType not in _EMBEDDING_RIGHTS:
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
    ids, widths, ink = [], [], []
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
        ink.append(_placement_ink(glyf[glyph], bounds, bearing, scale))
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
        tuple(ink),
    )
