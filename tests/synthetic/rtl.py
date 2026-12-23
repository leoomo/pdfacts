"""A page of right-to-left text (#210): three runs of Arabic letters at one
baseline, drawn left to right, each a hex string of a Type0 font of
Identity-H whose /ToUnicode maps the CIDs to Arabic letters; beside them a
simple font whose code 32 is a space, drawn between the runs or not.

PDFium puts a space of its own between the runs whether or not the file
draws one, and where it does, a drawn space is given no more (measured,
issue #210, last comment): with the runs drawn apart, the own space of the
Arabic text is one of no text object and not said generated — the
characters the fix of #210 leaves out.

The table holds each run's start, the leftmost drawn origin, and its codes;
every expected value follows from it (AGENTS.md, rule 2): the letters are
the codes through the /ToUnicode map, V1 reads each run right to left and
the runs in content order, V2 keeps the drawn order, and the origin of the
code drawn `i`-th in a run is its start plus `i` times 36 (the sizes are
1 with the matrix at 36).
"""

from __future__ import annotations

from synthetic.builder import build, stream

TO_UNICODE = {
    0x15: 0x623,
    0x20: 0x62E,
    0x28: 0x62F,
    0x32: 0x631,
    0x41: 0x628,
    0x45: 0x639,
}

# Each run: its start, the leftmost drawn origin, and its codes.
RUNS = {
    "drawn": [
        (160.0, (0x41, 0x45, 0x20, 0x45, 0x41, 0x15, 0x45)),
        (287.8, (0x45, 0x41, 0x20, 0x32, 0x28, 0x45)),
        (419.2, (0x45, 0x45, 0x20, 0x41, 0x20, 0x15, 0x45)),
    ],
    "own": [
        (160.0, (0x41, 0x45, 0x20, 0x45, 0x41, 0x15, 0x45)),
        (480.4, (0x45, 0x41, 0x20, 0x32, 0x28, 0x45)),
        (815.2, (0x45, 0x45, 0x20, 0x41, 0x20, 0x15, 0x45)),
    ],
}

_HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
_TYPE0 = (
    b"<< /Type /Font /Subtype /Type0 /BaseFont /ABCDEF+Rtl /Encoding /Identity-H"
    b" /DescendantFonts [8 0 R] /ToUnicode 9 0 R >>"
)
_DESCENDANT = (
    b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /ABCDEF+Rtl"
    b" /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >>"
    b" /DW 1000 /FontDescriptor 10 0 R >>"
)
_TO_UNICODE = (
    b"/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
    b"1 begincodespacerange\n<0015> <0045>\nendcodespacerange\n"
    b"6 beginbfchar\n"
    b"<0015> <0623>\n<0020> <062E>\n<0028> <062F>\n<0032> <0631>\n"
    b"<0041> <0628>\n<0045> <0639>\n"
    b"endbfchar\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend"
)
_DESCRIPTOR = (
    b"<< /Type /FontDescriptor /FontName /ABCDEF+Rtl /Flags 4 /FontBBox [0 -200 1000 900]"
    b" /ItalicAngle 0 /Ascent 900 /Descent -200 /CapHeight 700 /StemV 80 >>"
)


def letters(variant: str) -> list[int]:
    """The letters of the runs, in V1's reading order: the runs in content
    order, each run right to left."""
    out: list[int] = []
    for _, codes in RUNS[variant]:
        out.extend(TO_UNICODE[code] for code in reversed(codes))
    return out


def origins(variant: str) -> list[float]:
    """The origins of V1's reading order: the code drawn `i`-th in a run
    sits at its start plus `i` times 36, and the run is read right to
    left."""
    out: list[float] = []
    for start, codes in RUNS[variant]:
        n = len(codes)
        out.extend(start + (n - 1 - i) * 36.0 for i in range(n))
    return out


def v2_texts(variant: str) -> list[int]:
    """The glyphs of TextRules.V2: the codes in the drawn order, with the
    code 32 the file draws between the runs, none of PDFium's own."""
    out: list[int] = []
    runs = RUNS[variant]
    for index, (_, codes) in enumerate(runs):
        out.extend(TO_UNICODE[code] for code in codes)
        if index + 1 < len(runs) and variant == "drawn":
            out.append(0x20)
    return out


def own_space_origins(variant: str) -> list[float]:
    """Where PDFium puts its own spaces: right of each run's right end,
    between the runs."""
    out = []
    for index, (start, codes) in enumerate(RUNS[variant]):
        if index + 1 < len(RUNS[variant]):
            out.append(start + len(codes) * 36.0 + 1.0)
    return out


def rtl_file(*, drawn_spaces: bool = True) -> bytes:
    """The page: the runs drawn one after another at one baseline, the
    space of the simple font drawn between them, or not. PDFium composes
    the runs of right-to-left text as a line of its own, so the steps
    between the runs are fixed here, and the table's starts are what the
    construction gives (measured, issue #210)."""
    hexes = [b"".join(b"%04X" % code for code in codes) for _, codes in RUNS["drawn"]]
    if drawn_spaces:
        content = (
            b"BT /F1 1 Tf 36 0 0 36 160 733 Tm <" + hexes[0] + b"> Tj"
            b" /F2 1 Tf 3.26 0 TD ( ) Tj /F1 1 Tf 0.29 0 TD <" + hexes[1] + b"> Tj"
            b" /F2 1 Tf 3.36 0 TD ( ) Tj /F1 1 Tf 0.29 0 TD <" + hexes[2] + b"> Tj ET"
        )
    else:
        content = (
            b"BT /F1 1 Tf 36 0 0 36 160 733 Tm <" + hexes[0] + b"> Tj"
            b" 8.9 0 TD <" + hexes[1] + b"> Tj"
            b" 9.3 0 TD <" + hexes[2] + b"> Tj ET"
        )
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1200 800] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        4: stream(content),
        5: _TYPE0,
        8: _DESCENDANT,
        9: stream(_TO_UNICODE),
        10: _DESCRIPTOR,
        11: _DESCRIPTOR,
    }
    if drawn_spaces:
        objects[6] = (
            b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+RtlSpace"
            b" /Encoding /WinAnsiEncoding /FirstChar 9 /LastChar 32"
            b" /Widths [400 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 250]"
            b" /FontDescriptor 11 0 R >>"
        )
        objects[3] = objects[3].replace(
            b"/Font << /F1 5 0 R >>", b"/Font << /F1 5 0 R /F2 6 0 R >>"
        )
    return build(objects, 1)
