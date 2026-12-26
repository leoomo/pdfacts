"""The text state of a content stream, and the codes it shows: ISO 32000-1,
8.4 (graphics state), 9.3 (text state) and 9.4 (text objects).

backends/qpdf.py reads the operators on QPDF's tokens and calls a TextMachine
with plain values; the machine keeps the state and makes a ContentGlyph for
each code a string shows. What it cannot read raises TextUnread with the
reason the page's text is unknown for.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import MAX_EMAX, MIN_EMIN, ROUND_HALF_EVEN, Context, Decimal

from pdfacts.backends.fonts import INVALID_TEXT, Font
from pdfacts.backends.protocols import ContentGlyph, Transform

IDENTITY: Transform = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

# An alpha as the content sets it: a number of ALPHAS, or, for one that is
# unknown, the (reason, detail) of the Unknown a glyph's becomes.
type Alpha = Decimal | tuple[str, str]

_SOFT_MASK = ("not-read", "a soft mask is set")

# Alphas are kept and multiplied with 50 digits and rounded to a float when the
# glyph is made. No positive number the file can write becomes 0 before that.
ALPHAS = Context(
    # Every value, for what is left out is taken from the caller's defaults.
    prec=50,
    rounding=ROUND_HALF_EVEN,
    Emin=MIN_EMIN,
    Emax=MAX_EMAX,
    capitals=1,
    clamp=0,
    flags=[],
    traps=[],
)


def _times(factor: Alpha, alpha: Alpha) -> Alpha:
    """The product; unknown as the first of the two that is."""
    if isinstance(factor, tuple):
        return factor
    if isinstance(alpha, tuple):
        return alpha
    return ALPHAS.multiply(factor, alpha)


class TextUnread(Exception):
    """The page's text cannot be read: `reason` is "not-read",
    "invalid-in-file" or "unreadable", as pdfacts.UnknownReason has them."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class TooMany(Exception):
    """More codes than the cap."""


def then(m: Transform, n: Transform) -> Transform:
    """The matrix that applies m first, then n (row vectors, as ISO 32000-1)."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (
        a * a2 + b * c2,
        a * b2 + b * d2,
        c * a2 + d * c2,
        c * b2 + d * d2,
        e * a2 + f * c2 + e2,
        e * b2 + f * d2 + f2,
    )


class _State:
    """The parts of the graphics state the text depends on.

    `fill_alpha` and `stroke_alpha` are as gs sets them (ISO 32000-1, 8.4.5);
    `soft_mask` is the (reason, detail) a soft mask makes both unknown for, or
    None where none is set. `group_alpha` is the alpha of the transparency groups the
    content is drawn in (11.6.6), 1 on the page. `font` is None before one is
    set, and where a gs left it unknown: `font_unknown` is the (reason, detail).
    Until text is shown with it, the font of a gs is the function that reads it.
    """

    __slots__ = ("ctm", "font", "size", "char_spacing", "word_spacing", "scale", "leading")
    __slots__ += ("render_mode", "rise")
    __slots__ += ("fill_alpha", "stroke_alpha", "soft_mask", "group_alpha")
    __slots__ += ("font_unknown",)

    def __init__(self) -> None:
        self.ctm: Transform = IDENTITY
        self.font: Font | Callable[[], Font] | None = None
        self.size = 0.0
        self.char_spacing = 0.0
        self.word_spacing = 0.0
        self.scale = 1.0
        self.leading = 0.0
        self.render_mode = 0
        self.rise = 0.0
        self.fill_alpha: Alpha = Decimal(1)
        self.stroke_alpha: Alpha = Decimal(1)
        self.soft_mask: tuple[str, str] | None = None
        self.group_alpha: Alpha = Decimal(1)
        self.font_unknown: tuple[str, str] | None = None

    def copy(self) -> _State:
        other = _State.__new__(_State)
        other.ctm = self.ctm
        other.font = self.font
        other.size = self.size
        other.char_spacing = self.char_spacing
        other.word_spacing = self.word_spacing
        other.scale = self.scale
        other.leading = self.leading
        other.render_mode = self.render_mode
        other.rise = self.rise
        other.fill_alpha = self.fill_alpha
        other.stroke_alpha = self.stroke_alpha
        other.soft_mask = self.soft_mask
        other.group_alpha = self.group_alpha
        other.font_unknown = self.font_unknown
        return other


# Text shown before any font is set.
_NO_FONT = ("invalid-in-file", "the content shows text before Tf or gs sets a font")


class TextMachine:
    """The text state of one page's content, and the glyphs it shows."""

    def __init__(self, cap: int | None) -> None:
        self.glyphs: list[ContentGlyph] = []
        # Where each operator that shows a string begins (ContentText.shows).
        self.shows: list[tuple[int, float, float]] = []
        self._cap = cap
        self._state = _State()
        self._saved: list[_State] = []
        # For each form being drawn, the number of states saved when it began:
        # its own Q cannot restore what was saved before it.
        self._floors: list[int] = []
        self._matrix: Transform = IDENTITY  # Tm
        self._line: Transform = IDENTITY  # Tlm
        # Why Tm is unknown, until an operator sets it from Tlm or anew.
        self._matrix_unknown: tuple[str, str] | None = None
        # The fonts of a gs, not read yet, that Tm was moved with since then.
        self._matrix_fonts: list[Callable[[], Font]] = []

    # Graphics state: q, Q, cm.

    def save(self) -> None:
        self._saved.append(self._state.copy())

    def restore(self) -> None:
        # A Q without its q, in the page or in a form, is passed over.
        if len(self._saved) > (self._floors[-1] if self._floors else 0):
            self._state = self._saved.pop()

    def concat(self, matrix: Transform) -> None:
        self._state.ctm = then(matrix, self._state.ctm)

    def begin_form(self, matrix: Transform, group: bool | tuple[str, str] = False) -> None:
        """Do: the state saved, then the form's /Matrix (8.10.1).

        A form that is a transparency `group` is drawn with the nonstroking
        alpha, and its content starts from alphas of 1 and no soft mask
        (11.6.6). `group` is a (reason, detail) where that is unknown.
        """
        self.save()
        self.concat(matrix)
        if group:
            state = self._state
            alpha = state.soft_mask or _times(state.group_alpha, state.fill_alpha)
            state.group_alpha = group if isinstance(group, tuple) else alpha
            state.fill_alpha = state.stroke_alpha = Decimal(1)
            state.soft_mask = None
        self._floors.append(len(self._saved))

    def alphas_initial(self) -> bool:
        """Whether the alphas are 1 and no soft mask is set, so that a form is
        drawn alike whether it is a transparency group or not."""
        state = self._state
        return state.fill_alpha == 1 and state.stroke_alpha == 1 and state.soft_mask is None

    def end_form(self) -> None:
        """The state saved when the form began, whatever the form left."""
        floor = self._floors.pop()
        while len(self._saved) >= floor:
            self._state = self._saved.pop()

    # Text objects and the text state.

    def begin(self) -> None:
        self._place(IDENTITY)

    def char_spacing(self, value: float) -> None:
        self._state.char_spacing = value

    def word_spacing(self, value: float) -> None:
        self._state.word_spacing = value

    def horizontal_scaling(self, percent: float) -> None:
        self._state.scale = percent / 100

    def leading(self, value: float) -> None:
        self._state.leading = value

    def render_mode(self, mode: int) -> None:
        self._state.render_mode = mode

    def rise(self, value: float) -> None:
        self._state.rise = value

    def font(self, font: Font | Callable[[], Font], size: float) -> None:
        self._state.font = font
        self._state.size = size
        self._state.font_unknown = None

    def font_unknown(self, unknown: tuple[str, str]) -> None:
        """gs with a font that is not known: text before the next font is not
        read, and the font set before is not used for it."""
        self._state.font = None
        self._state.font_unknown = unknown

    def extgstate(
        self, fill: Alpha | None, stroke: Alpha | None, soft_mask: bool | tuple[str, str] | None
    ) -> None:
        """gs: None leaves what the state holds; `soft_mask` is whether one is
        set, or a (reason, detail) where that is unknown."""
        if fill is not None:
            self._state.fill_alpha = fill
        if stroke is not None:
            self._state.stroke_alpha = stroke
        if soft_mask is not None:
            self._state.soft_mask = _SOFT_MASK if soft_mask is True else soft_mask or None

    def move(self, tx: float, ty: float) -> None:
        """Td: the start of the next line, offset from the start of this one."""
        self._place(then((1.0, 0.0, 0.0, 1.0, tx, ty), self._line))

    def set_matrix(self, matrix: Transform) -> None:
        """Tm."""
        self._place(matrix)

    def _place(self, matrix: Transform) -> None:
        """Tm and Tlm, whatever moved Tm before."""
        self._matrix = self._line = matrix
        self._matrix_unknown = None
        self._matrix_fonts = []

    def next_line(self) -> None:
        """T*: as Td 0 -leading."""
        self.move(0.0, -self._state.leading)

    # Showing text.

    def show(self, *items: bytes | float) -> None:
        """Tj with its string, TJ with the strings and numbers of its array."""
        begun = False
        for item in items:
            if not isinstance(item, bytes):
                self._adjust(item)
            elif item:
                self._show(item, begun)
                begun = True

    def _show(self, data: bytes, begun: bool) -> None:
        """Each code of `data`, advanced by its width and the spacing. The
        operator's first string where not `begun`."""
        state = self._state
        font = state.font
        if font is None:
            raise TextUnread(*(state.font_unknown or _NO_FONT))
        if not isinstance(font, Font):
            font = state.font = font()
        if self._matrix_unknown is not None:
            raise TextUnread(*self._matrix_unknown)
        # A font that writes vertically moves Tm otherwise; it is not read.
        while self._matrix_fonts:
            self._matrix_fonts[-1]()
            self._matrix_fonts.pop()
        size, scale = state.size, state.scale
        fill = state.soft_mask or _times(state.group_alpha, state.fill_alpha)
        stroke = state.soft_mask or _times(state.group_alpha, state.stroke_alpha)
        spacing = after_space = state.char_spacing
        if not font.two_bytes:
            after_space += state.word_spacing
        # Along a string the matrices change in their translation alone, so the rest
        # of `rendering` is worked out once.
        a, b, c, d, e, f = self._matrix
        rise = state.rise
        matrix = then(then((size * scale, 0.0, 0.0, size, 0.0, rise), self._matrix), state.ctm)
        if not begun:
            # Size and horizontal scaling do not enter the translation.
            self.shows.append((len(self.glyphs), matrix[4], matrix[5]))
        rendering = matrix[:4]
        a2, b2, c2, d2, e2, f2 = state.ctm
        rise_x, rise_y = rise * c, rise * d
        glyphs, cap = self.glyphs, self._cap
        for code in font.codes(data) if font.two_bytes else data:
            width = font.width(code)
            if width is None:
                raise TextUnread(
                    "not-read", "pdfacts does not read the width of a code its metrics lack"
                )
            text = font.text(code)
            invalid = text is INVALID_TEXT
            x, y = rise_x + e, rise_y + f
            glyphs.append(
                ContentGlyph(
                    text=None if invalid else text,  # type: ignore[arg-type]
                    text_invalid=invalid,
                    matrix=(*rendering, x * a2 + y * c2 + e2, x * b2 + y * d2 + f2),
                    width=width,
                    ascent=font.ascent,
                    descent=font.descent,
                    heights_invalid=font.heights_invalid,
                    render_mode=state.render_mode,
                    font_name=font.name,
                    fill_alpha=fill,
                    stroke_alpha=stroke,
                )
            )
            if cap is not None and len(glyphs) > cap:
                raise TooMany()
            advance = (width * size + (after_space if code == 32 else spacing)) * scale
            e += advance * a
            f += advance * b
        self._matrix = (a, b, c, d, e, f)

    def _adjust(self, amount: float) -> None:
        """A number of TJ: thousandths of a unit of text space, against the
        writing direction. The unit is the size, which a gs may have left
        unknown with the font: then so is the place of the text after it. The
        font of a gs is read when text is shown at that place; at size 0 no
        number moves it."""
        if not amount:
            return
        font = self._state.font
        if self._state.font_unknown is not None:
            self._matrix_unknown = self._state.font_unknown
        elif font is not None and not isinstance(font, Font) and self._state.size:
            if self._matrix_fonts[-1:] != [font]:
                self._matrix_fonts.append(font)
        self._advance(-amount / 1000 * self._state.size * self._state.scale)

    def _advance(self, tx: float) -> None:
        self._matrix = then((1.0, 0.0, 0.0, 1.0, tx, 0.0), self._matrix)
