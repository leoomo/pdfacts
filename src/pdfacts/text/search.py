"""Literal page search with a source position for each code point."""

from dataclasses import dataclass
from unicodedata import category

from pdfacts.core.document import Document
from pdfacts.core.geometry import Quad
from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown, UnknownReason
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


def _match(
    page: int, rules: TextRules, needle: str, positions: list[_Position], chars: tuple[Glyph, ...]
) -> TextMatch | Unknown:
    indices = []
    spans: dict[int, Quad] = {}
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
        first = spans.get(line, box)
        spans[line] = Quad(first.p1, box.p2, box.p3, first.p4)
    assert "".join(spelling) == needle
    return TextMatch(
        page_index=page, rules=rules, glyphs=tuple(indices), quads=tuple(spans.values())
    )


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
