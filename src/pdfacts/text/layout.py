"""Words and lines: glyphs joined by the pen's movement along the baseline.

docs/conventions.md, "Glyphs, words and lines", states the rule in prose;
each threshold is pinned by a test on constructed values. The thresholds
follow the approach of MuPDF's structured text, recalled, not copied
(docs/provenance.md).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pdfacts.core.geometry import Point, Rect
from pdfacts.core.made import made, rect
from pdfacts.core.refs import _is_int
from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown
from pdfacts.text.angles import unit_of
from pdfacts.text.glyphs import UPRIGHT_DEGREES, Glyph, _text

# In units of the glyph's size: a gap forward from SPACE on ends a word; a step
# of LINE or more forward or back, or a baseline off by LINE or more, begins a
# new line.
SPACE = 0.15
LINE = 0.8


def _page(value: object) -> None:
    if not _is_int(value):
        raise TypeError(f"page_index must be an int, not {type(value).__name__}")
    if value < 0:  # type: ignore[operator]
        raise ValueError(f"page_index starts at 0, not {value}")


def _indices(value: object, name: str) -> None:
    if not isinstance(value, tuple) or not value:
        raise TypeError(f"{name} must be a tuple of at least one index")
    for index in value:
        if not _is_int(index):
            raise TypeError(f"{name} holds ints, not {type(index).__name__}")
        if index < 0:
            raise ValueError(f"{name} holds indices from 0, not {index}")
    if list(value) != sorted(set(value)):
        raise ValueError(f"{name} holds each index once, in order")


@dataclass(frozen=True, slots=True, kw_only=True)
class Word:
    """Glyphs of one line with no space between them.

    - `page_index`: The page, from 0.
    - `glyphs`: The glyphs' indices on the page, in content order, none of
      them white space.
    - `text`: Their text, with `TextRules.V1` U+0002 written as "-"; unknown
      where the text of one of them is.
    - `box`: The rectangle that holds their boxes, in user space.
    """

    page_index: int
    glyphs: tuple[int, ...]
    text: str | Unknown
    box: Rect

    def __post_init__(self) -> None:
        _page(self.page_index)
        _indices(self.glyphs, "glyphs")
        _text(self.text, "text")
        if not isinstance(self.box, Rect):
            raise TypeError(f"box must be a Rect, not {type(self.box).__name__}")


@dataclass(frozen=True, slots=True, kw_only=True)
class Line:
    """Words one after another along one baseline.

    - `page_index`: The page, from 0.
    - `words`: The words' indices on the page, in content order.
    - `text`: Their text, one space between two; unknown where the text of one
      of them is.
    - `box`: The rectangle that holds their boxes, in user space, and with
      `TextRules.V2` and `V3` those of the white space glyphs on the line.
    """

    page_index: int
    words: tuple[int, ...]
    text: str | Unknown
    box: Rect

    def __post_init__(self) -> None:
        _page(self.page_index)
        _indices(self.words, "words")
        _text(self.text, "text")
        if not isinstance(self.box, Rect):
            raise TypeError(f"box must be a Rect, not {type(self.box).__name__}")


def _turned(direction: float, held: float | None) -> bool:
    """Whether `direction` turns from `held` by more than a glyph stays
    upright (UPRIGHT_DEGREES), the shorter way round."""
    if held is None:
        return False
    turn = abs(direction - held) % 360
    return min(turn, 360 - turn) > UPRIGHT_DEGREES


def words_and_lines(
    page_index: int, glyphs: Sequence[Glyph], rules: TextRules = TextRules.V1
) -> tuple[tuple[Word, ...], tuple[Line, ...]]:
    """The page's words and lines from its glyphs in content order, by the
    rule set `rules`: the same steps for all; with TextRules.V1 a word's
    text writes U+0002 as "-", from V2 on a line's box also holds the boxes
    of the white space glyphs on the line; with TextRules.V3 the rotated
    glyphs take part too.

    With V1 and V2 only upright glyphs whose box is known take part; the
    others are passed over. With V3 every glyph whose box is known takes
    part, and a line holds one direction: a glyph whose direction turns
    from the direction its line holds by more than UPRIGHT_DEGREES begins
    a new line, which then holds its direction. For each glyph that takes
    part after the first, the step from where the glyph before that took
    part ended along its baseline to this glyph's origin is measured in
    units of this glyph's size, along its baseline and across it. Across by
    LINE or more either way, or along by LINE or more either way, begins a
    new line; along by SPACE or more forward ends a word; a smaller step, or
    a step back, keeps the glyph in the word. A glyph of white space ends a
    word and is in none, and moves the pen like any glyph. A step that is beyond
    what a float holds begins a new line. A line without a
    word is none.
    """
    lines: list[list[list[int]]] = []
    # For each line, the corners of the white space glyphs on it.
    spaces: list[list[Point]] = []
    # The direction the line being built holds (V3); unused before it begins.
    held: float | None = None
    pen: tuple[float, float] | None = None
    turned = rules is TextRules.V3
    for glyph in glyphs:
        box = glyph.quad
        if (not turned and glyph.upright is not True) or isinstance(box, Unknown):
            continue
        origin, size, direction = glyph.origin, glyph.size, glyph.direction
        assert not isinstance(origin, Unknown)
        assert not isinstance(size, Unknown) and not isinstance(direction, Unknown)
        x, y = origin.x, origin.y
        ux, uy = unit_of(direction)
        if pen is None:
            lines.append([[]])
            spaces.append([])
            held = direction
        else:
            dx, dy = x - pen[0], y - pen[1]
            step = (dx * ux + dy * uy) / size
            off = (-dx * uy + dy * ux) / size
            # Written so that a step beyond a float, infinite or no number, is no
            # small one.
            near = abs(off) < LINE and abs(step) < LINE
            if not near or (turned and _turned(direction, held)):
                lines.append([[]])
                spaces.append([])
                held = direction
            elif step >= SPACE:
                lines[-1].append([])
        p1, p2, p3, p4 = box.p1, box.p2, box.p3, box.p4
        text = glyph.text
        if isinstance(text, str) and text.isspace():
            lines[-1].append([])
            if rules is not TextRules.V1:
                spaces[-1].extend((p1, p2, p3, p4))
        else:
            lines[-1][-1].append(glyph.ref.glyph_index)
        end = max(
            (p1.x - x) * ux + (p1.y - y) * uy,
            (p2.x - x) * ux + (p2.y - y) * uy,
            (p3.x - x) * ux + (p3.y - y) * uy,
            (p4.x - x) * ux + (p4.y - y) * uy,
        )
        pen = (x + end * ux, y + end * uy)
    by_index = {glyph.ref.glyph_index: glyph for glyph in glyphs}
    marker = rules is TextRules.V1
    words: list[Word] = []
    found_lines: list[Line] = []
    for groups, white in zip(lines, spaces, strict=True):
        indices = []
        for group in groups:
            if group:
                indices.append(len(words))
                words.append(_word(page_index, [by_index[i] for i in group], marker))
        if indices:
            extra = white if rules is not TextRules.V1 else []
            found_lines.append(_line(page_index, indices, [words[i] for i in indices], extra))
    return tuple(words), tuple(found_lines)


def _bounds(points: list[Point]) -> Rect:
    xs = [p.x for p in points]
    ys = [p.y for p in points]
    return rect(min(xs), min(ys), max(xs), max(ys))


def _word(page_index: int, glyphs: list[Glyph], marker: bool) -> Word:
    """A word; with `marker`, U+0002, PDFium's line-end hyphen, written as "-"."""
    unknown = next((g.text for g in glyphs if isinstance(g.text, Unknown)), None)
    texts = (g.text for g in glyphs if isinstance(g.text, str))
    text = "".join(t.replace("\x02", "-") for t in texts) if marker else "".join(texts)
    corners = [p for g in glyphs for p in (g.quad.p1, g.quad.p2, g.quad.p3, g.quad.p4)]  # type: ignore[union-attr]
    return made(
        Word,
        page_index=page_index,
        glyphs=tuple(g.ref.glyph_index for g in glyphs),
        text=unknown if unknown is not None else text,
        box=_bounds(corners),
    )


def _line(page_index: int, indices: list[int], words: list[Word], extra: list[Point]) -> Line:
    """A line; its box holds its words' boxes and the points `extra`."""
    unknown = next((w.text for w in words if isinstance(w.text, Unknown)), None)
    text = unknown if unknown is not None else " ".join(w.text for w in words)  # type: ignore[misc]
    # A word already has a rectangle. Take its extrema directly instead
    # of building four temporary points to recover the same bounds.
    xs = [x for w in words for x in (w.box.x0, w.box.x1)]
    ys = [y for w in words for y in (w.box.y0, w.box.y1)]
    for p in extra:
        xs.append(p.x)
        ys.append(p.y)
    box = rect(min(xs), min(ys), max(xs), max(ys))
    return made(Line, page_index=page_index, words=tuple(indices), text=text, box=box)
