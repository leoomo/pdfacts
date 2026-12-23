"""The rule sets of glyphs(), words() and lines() (docs/conventions.md,
"Glyphs, words and lines"). In core because a GlyphRef names the one its glyph
was counted with."""

from __future__ import annotations

from enum import StrEnum


class TextRules(StrEnum):
    # M4a's rules: the characters PDFium's text interface reads.
    V1 = "v1"
    # M4b's rules: the codes the content shows, read on QPDF's tokens.
    V2 = "v2"
    # M5b's rules: V2's glyphs, and its words and lines take the rotated
    # ones too, each line holding one direction.
    V3 = "v3"
