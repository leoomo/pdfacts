"""The rule sets of glyphs(), words() and lines() (docs/conventions.md,
"Glyphs, words and lines"). In core because a GlyphRef names the one its glyph
was counted with."""

from __future__ import annotations

from enum import StrEnum


class TextRules(StrEnum):
    """The rule sets of `glyphs()`, `words()` and `lines()`.

    - `V1`: The characters PDFium's text interface reads, which leaves out part of
      the white space.
    - `V2`: The codes the page's content shows, white space included, read on
      QPDF's tokens.
    - `V3`: The glyphs of V2 but for `hyphen`, which depends on the lines, and
      words and lines that take the rotated ones too, each line holding one
      direction.
    """

    V1 = "v1"
    V2 = "v2"
    V3 = "v3"
