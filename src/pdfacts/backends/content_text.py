"""The text state of a content stream, and the codes it shows: ISO 32000-1,
8.4 (graphics state), 9.3 (text state) and 9.4 (text objects).

backends/qpdf.py reads the operators on QPDF's tokens and calls a TextMachine
with plain values; the machine keeps the state and makes a ContentGlyph for
each code a string shows. What it cannot read raises TextUnread with the
reason the page's text is unknown for.
"""

from __future__ import annotations

from decimal import Context, Decimal, localcontext

from pdfacts.backends.fonts import INVALID_TEXT, Font
from pdfacts.backends.protocols import ContentGlyph, Transform

IDENTITY: Transform = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

# A value the file does not allow, or that pdfacts cannot know, is kept in
# the state as the (reason, detail) of the Unknown a glyph's alpha becomes.
# A soft mask makes the alphas of the glyphs drawn under it unknown, not-read.
_SOFT_MASK: tuple[str, str] = ("not-read", "a soft mask is set")


# Exact multiplication: at most 41 factors go into one product (40 form
# levels and the text state itself, _FORM_DEPTH in qpdf.py); the context's
# precision and exponent range hold thousands of digits a factor, so no
# factor is rounded and none traps on its exponent, whatever its order.
_ALPHA_CONTEXT = Context(prec=10000, Emin=-(10**12), Emax=10**12)


def multiplied(factor, alpha):
    """`factor` * `alpha`, an exact Decimal or the (reason, detail) pair of
    an Unknown: an unknown operand's pair is the product, and exact zero
    times a known positive number is exact zero. Factors are carried as
    Decimals and rounded to float once, when the glyph is made (the second
    review of #165)."""
    if isinstance(factor, tuple):
        return factor
    if isinstance(alpha, tuple):
        return alpha
    with localcontext(_ALPHA_CONTEXT):
        return factor * alpha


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

    `fill_alpha` and `stroke_alpha` are the nonstroking and the stroking
    alpha a `gs` sets (ISO 32000-1, 8.4.5); `soft_mask` whether one is set;
    `factor` the alpha of the transparency groups the content is drawn in
    (11.6.6), 1.0 on the page. An alpha that cannot be known is the
    (reason, detail) of the Unknown in place of the number.
    """

    __slots__ = ("ctm", "font", "size", "char_spacing", "word_spacing", "scale", "leading")
    __slots__ += ("render_mode", "rise")
    __slots__ += ("fill_alpha", "stroke_alpha", "soft_mask", "factor")

    def __init__(self) -> None:
        self.ctm: Transform = IDENTITY
        self.font: Font | None = None
        self.size = 0.0
        self.char_spacing = 0.0
        self.word_spacing = 0.0
        self.scale = 1.0
        self.leading = 0.0
        self.render_mode = 0
        self.rise = 0.0
        self.fill_alpha: Decimal | tuple[str, str] = Decimal(1)
        self.stroke_alpha: Decimal | tuple[str, str] = Decimal(1)
        self.soft_mask: bool = False
        self.factor: Decimal | tuple[str, str] = Decimal(1)

    def copy(self) -> _State:
        other = _State.__new__(_State)
        for name in _State.__slots__:
            setattr(other, name, getattr(self, name))
        return other


class TextMachine:
    """The text state of one page's content, and the glyphs it shows."""

    def __init__(self, cap: int | None) -> None:
        self.glyphs: list[ContentGlyph] = []
        self._cap = cap
        self._state = _State()
        self._saved: list[_State] = []
        # For each form being drawn, the number of states saved when it began:
        # its own Q cannot restore what was saved before it.
        self._floors: list[int] = []
        self._matrix: Transform = IDENTITY  # Tm
        self._line: Transform = IDENTITY  # Tlm

    # Graphics state: q, Q, cm.

    def save(self) -> None:
        self._saved.append(self._state.copy())

    def restore(self) -> None:
        # A Q without its q, in the page or in a form, is passed over.
        if len(self._saved) > (self._floors[-1] if self._floors else 0):
            self._state = self._saved.pop()

    def concat(self, matrix: Transform) -> None:
        self._state.ctm = then(matrix, self._state.ctm)

    def begin_form(self, matrix: Transform, group: bool = False, factor=None) -> None:
        """Do: the state saved, then the form's /Matrix (8.10.1). A form that
        is a transparency group is drawn with the nonstroking alpha of where
        it is drawn; its content starts from 1 and no soft mask (11.6.6).
        `factor` gives the groups' factor where it could not be read."""
        self.save()
        self.concat(matrix)
        state = self._state
        if group:
            if factor is None:
                if state.soft_mask:
                    state.factor = _SOFT_MASK
                else:
                    state.factor = multiplied(state.factor, state.fill_alpha)
            else:
                state.factor = factor
            state.fill_alpha = Decimal(1)
            state.stroke_alpha = Decimal(1)
            state.soft_mask = False
        self._floors.append(len(self._saved))

    def alphas_initial(self) -> bool:
        """Whether the alphas are as they start, alphas of 1 and no soft
        mask: whether a form is a transparency group cannot then change what
        its text is painted with, and a group and a plain form give the
        same."""
        return (
            self._state.fill_alpha == 1.0
            and self._state.stroke_alpha == 1.0
            and self._state.soft_mask is False
        )

    def end_form(self) -> None:
        """The state saved when the form began, whatever the form left."""
        floor = self._floors.pop()
        while len(self._saved) >= floor:
            self._state = self._saved.pop()

    # Text objects and the text state.

    def begin(self) -> None:
        self._matrix = self._line = IDENTITY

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

    def font(self, font: Font, size: float) -> None:
        self._state.font = font
        self._state.size = size

    def extgstate(self, fill, stroke, mask) -> None:
        """gs (ISO 32000-1, 8.4.5): each of `fill` and `stroke` a Decimal or
        an (reason, detail) pair, None for a /ca or a /CA absent, which
        leaves the state as it is; `mask` True where a soft mask is read as
        set, False where the name /None unsets it, None where /SMask is
        absent or its state was not read, which leaves the mask as it was."""
        if fill is not None:
            self._state.fill_alpha = fill
        if stroke is not None:
            self._state.stroke_alpha = stroke
        if mask is True or mask is False:
            self._state.soft_mask = mask

    def move(self, tx: float, ty: float) -> None:
        """Td: the start of the next line, offset from the start of this one."""
        self._line = then((1.0, 0.0, 0.0, 1.0, tx, ty), self._line)
        self._matrix = self._line

    def set_matrix(self, matrix: Transform) -> None:
        """Tm."""
        self._matrix = self._line = matrix

    def next_line(self) -> None:
        """T*: as Td 0 -leading."""
        self.move(0.0, -self._state.leading)

    # Showing text.

    def show(self, data: bytes) -> None:
        """Tj: each code of `data`, advanced by its width and the spacing."""
        state = self._state
        font = state.font
        if font is None:
            raise TextUnread("invalid-in-file", "the content shows text before Tf sets a font")
        size, scale = state.size, state.scale
        # The alphas of the text state (8.4.5, 11.6.6): the groups' factor
        # times the nonstroking and the stroking alpha; a soft mask set
        # makes them unknown, not-read, until it is unset or restored.
        if state.soft_mask:
            fill = stroke = _SOFT_MASK
        else:
            fill = multiplied(state.factor, state.fill_alpha)
            stroke = multiplied(state.factor, state.stroke_alpha)
        for code in font.codes(data):
            width = font.width(code)
            if width is None:
                raise TextUnread(
                    "not-read", "pdfacts does not read the width of a code its metrics lack"
                )
            text = font.text(code)
            invalid = text is INVALID_TEXT
            rendering = then(
                then((size * scale, 0.0, 0.0, size, 0.0, state.rise), self._matrix), state.ctm
            )
            self.glyphs.append(
                ContentGlyph(
                    text=None if invalid else text,  # type: ignore[arg-type]
                    text_invalid=invalid,
                    matrix=rendering,
                    width=width,
                    ascent=font.ascent,
                    descent=font.descent,
                    heights_invalid=font.heights_invalid,
                    render_mode=state.render_mode,
                    fill_alpha=fill,
                    stroke_alpha=stroke,
                )
            )
            if self._cap is not None and len(self.glyphs) > self._cap:
                raise TooMany()
            spacing = state.char_spacing
            if code == 32 and not font.two_bytes:
                spacing += state.word_spacing
            self._advance((width * size + spacing) * scale)

    def adjust(self, amount: float) -> None:
        """A number of TJ: thousandths of a unit of text space, against the
        writing direction."""
        self._advance(-amount / 1000 * self._state.size * self._state.scale)

    def _advance(self, tx: float) -> None:
        self._matrix = then((1.0, 0.0, 0.0, 1.0, tx, 0.0), self._matrix)
