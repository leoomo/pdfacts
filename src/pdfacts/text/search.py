"""Literal page search with a source position for each code point."""

import math
from dataclasses import dataclass
from unicodedata import category

from pdfacts.core.document import Document
from pdfacts.core.geometry import Point, Quad
from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.text.angles import unit_of
from pdfacts.text.glyphs import Glyph
from pdfacts.text.layout import _indices, _page
from pdfacts.text.reader import glyphs, lines, words


@dataclass(frozen=True, slots=True, kw_only=True)
class TextMatch:
    """One literal occurrence in the chosen layout.

    - `page_index`: Page from zero.
    - `rules`: Rule set that counted the glyphs.
    - `glyphs`: Non-space glyph indices in content order.
    - `quads`: One user-space quadrilateral per contributing line, in line order.
    """

    page_index: int
    rules: TextRules
    glyphs: tuple[int, ...]
    quads: tuple[Quad, ...]

    def __post_init__(self) -> None:
        _page(self.page_index)
        _indices(self.glyphs, "glyphs")
        if not isinstance(self.rules, TextRules):
            raise TypeError("rules must be TextRules")
        if (
            not isinstance(self.quads, tuple)
            or not self.quads
            or not all(isinstance(q, Quad) for q in self.quads)
        ):
            raise TypeError("quads must be a nonempty tuple of Quad")


# Line, glyph and code point within that glyph. Inserted spaces have no source.
type _Position = tuple[int, int, int] | None


def _spelling(glyph: Glyph, rules: TextRules) -> str:
    text = glyph.text
    assert isinstance(text, str)
    return text.replace("\x02", "-") if rules is TextRules.V1 else text


def _span(line: int, first: Glyph, last: Glyph) -> Quad | Unknown:
    a, b = first.quad, last.quad
    assert isinstance(a, Quad) and isinstance(b, Quad)
    if first is last:
        return a
    why = Unknown(
        UnknownReason.UNREADABLE,
        f"line {line}, glyphs {first.ref.glyph_index} and {last.ref.glyph_index}: "
        "cannot pair highlight edges",
    )
    if isinstance(first.direction, Unknown):
        return why
    ux, uy = unit_of(first.direction)

    def side(p: Point, q: Point) -> float:
        return ux * (q.y - p.y) - uy * (q.x - p.x)

    start, end = side(a.p1, a.p4), side(b.p2, b.p3)
    if not start or not end or not math.isfinite(start) or not math.isfinite(end):
        return why
    second, third = (b.p2, b.p3) if (start > 0) == (end > 0) else (b.p3, b.p2)
    corners = (a.p1, second, third, a.p4)
    # Opposite segments cross strictly when each straddles the other.
    # Coincident endpoints are allowed for a zero advance.
    turns = []
    for i, c in enumerate(corners):
        p, q = corners[i - 2], corners[i - 1]
        turn = (q.x - p.x) * (c.y - p.y) - (q.y - p.y) * (c.x - p.x)
        if not math.isfinite(turn):
            return why
        turns.append(turn)
    for i in (0, 1):
        x, y, z, w = turns[i:] + turns[:i]
        if (x < 0 < y or y < 0 < x) and (z < 0 < w or w < 0 < z):
            return why
    return Quad(*corners)


def _match(
    page: int, rules: TextRules, needle: str, positions: list[_Position], chars: tuple[Glyph, ...]
) -> TextMatch | Unknown:
    indices = []
    ends: dict[int, tuple[Glyph, Glyph]] = {}
    spelling = []
    for pos in positions:
        if pos is None:
            spelling.append(" ")
            continue
        line, index, offset = pos
        glyph = chars[index]
        spelling.append(_spelling(glyph, rules)[offset])
        if indices and indices[-1] == index:
            continue
        indices.append(index)
        box = glyph.quad
        if isinstance(box, Unknown):
            return Unknown(UnknownReason.UNREADABLE, f"line {line}, glyph {index}: {box.detail}")
        ends[line] = (ends[line][0] if line in ends else glyph, glyph)
    assert "".join(spelling) == needle
    spans = []
    for line, (first, last) in ends.items():
        span = _span(line, first, last)
        if isinstance(span, Unknown):
            return span
        spans.append(span)
    return TextMatch(page_index=page, rules=rules, glyphs=tuple(indices), quads=tuple(spans))


def find_text(
    document: Document,
    page_index: int,
    text: str,
    *,
    rules: TextRules | str = TextRules.V2,
    join_hyphens: bool = False,
) -> tuple[TextMatch, ...] | Unknown:
    """Leftmost non-overlapping literal matches in page lines, or why unknown.

    White space in the query separates words. A line break contributes one
    space unless join_hyphens removes a line-end hyphen and the break.
    Raises ValueError for empty or blank text, more than 4096 characters
    or a control character other than tab, LF or CR. The page readers'
    errors and limits apply.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if not isinstance(join_hyphens, bool):
        raise TypeError("join_hyphens must be a bool")
    if len(text) > 4096 or any(category(c) == "Cc" and c not in "\t\n\r" for c in text):
        raise ValueError("search text exceeds 4096 characters or contains a forbidden control")
    needle = " ".join(text.split())
    if not needle:
        raise ValueError("search text is empty")
    chosen = TextRules(rules)
    layout = lines(document, page_index, rules=chosen)
    if isinstance(layout, Unknown):
        return layout
    for number, line in enumerate(layout):
        if isinstance(line.text, Unknown):
            return Unknown(UnknownReason.UNREADABLE, f"line {number}: {line.text.detail}")
    tokens = words(document, page_index, rules=chosen)
    if isinstance(tokens, Unknown):
        return tokens
    chars = glyphs(document, page_index, rules=chosen)
    if isinstance(chars, Unknown):
        return chars
    covered = {index for line in layout for word in line.words for index in tokens[word].glyphs}
    for glyph in chars:
        index = glyph.ref.glyph_index
        if index in covered or (isinstance(glyph.text, str) and glyph.text.isspace()):
            continue
        if (
            chosen is not TextRules.V3
            and glyph.upright is False
            and isinstance(glyph.text, str)
            and isinstance(glyph.quad, Quad)
        ):
            continue
        causes = [
            f"{name}: {value.detail or value.reason.value}"
            for name, value in (
                ("text", glyph.text),
                ("orientation", glyph.upright),
                ("quad", glyph.quad),
            )
            if isinstance(value, Unknown)
        ]
        detail = ", ".join(causes) or "missing from layout"
        return Unknown(UnknownReason.UNREADABLE, f"glyph {index}: {detail}")
    pieces = []
    positions: list[_Position] = []
    markers = ("\x02",) if chosen is TextRules.V1 else ("-", "\xad")
    for number, line in enumerate(layout):
        assert isinstance(line.text, str)
        for word_no, word_index in enumerate(line.words):
            if word_no:
                positions.append(None)
            for index in tokens[word_index].glyphs:
                glyph = chars[index]
                positions.extend((number, index, k) for k in range(len(_spelling(glyph, chosen))))
        more = number + 1 < len(layout)
        last = chars[tokens[line.words[-1]].glyphs[-1]]
        if join_hyphens and more and last.text in markers:
            pieces.append(line.text[:-1])
            positions.pop()
        else:
            pieces.append(line.text)
            if more:
                pieces.append(" ")
                positions.append(None)
    haystack = "".join(pieces)
    assert len(positions) == len(haystack)
    results = []
    start = 0
    while (at := haystack.find(needle, start)) >= 0:
        start = at + len(needle)
        match = _match(page_index, chosen, needle, positions[at:start], chars)
        if isinstance(match, Unknown):
            return match
        results.append(match)
    return tuple(results)
