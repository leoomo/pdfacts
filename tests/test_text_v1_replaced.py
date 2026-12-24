"""What TextRules.V1 has in the place of the text a page shows, and V2 has as
shown (docs/conventions.md, "Glyphs, words and lines").

The words expected of V2 are those the content shows, the words expected of V1
those of the replacement the file states; both are arguments of the page built.
An engine upgrade that changes what V1 gives fails here.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import pdfacts
from pdfacts import TextRules

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, stream  # noqa: E402


def page(content: bytes, properties: bytes = b"", to_unicode: bytes = b"") -> bytes:
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding"
    if to_unicode:
        font += b" /ToUnicode 6 0 R"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> /Properties << /MC0 << " + properties + b" >> >>"
            b" >> >>",
            4: stream(content),
            5: font + b" >>",
            6: stream(to_unicode),
        },
        1,
    )


def to_unicode(text: str) -> bytes:
    """A CMap that maps the code of A to `text`."""
    return (
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def"
        b" /CMapType 2 def 1 begincodespacerange <00> <FF> endcodespacerange 1 beginbfchar"
        b" <41> <" + text.encode("utf-16-be").hex().encode() + b"> endbfchar endcmap end end"
    )


def glyphs(data: bytes, rules: TextRules) -> list[str]:
    with pdfacts.open(data) as document:
        return [glyph.text for glyph in pdfacts.glyphs(document, 0, rules=rules)]


def words(data: bytes, rules: TextRules) -> list[str]:
    with pdfacts.open(data) as document:
        return [word.text for word in pdfacts.words(document, 0, rules=rules)]


@pytest.mark.parametrize("named", [False, True], ids=["in the content", "in the resources"])
@pytest.mark.parametrize("replacement", ["x", "other", "replacement"])
def test_v1_has_the_replacement_of_actual_text_and_v2_the_text_shown(replacement, named):
    entry = b"/ActualText (" + replacement.encode() + b")"
    properties = b"/MC0" if named else b"<< " + entry + b" >>"
    data = page(
        b"BT /F1 10 Tf 100 700 Td (A ) Tj /Span " + properties + b" BDC (shown) Tj EMC ( B) Tj ET",
        entry if named else b"",
    )
    assert words(data, TextRules.V1) == ["A", replacement, "B"]
    assert words(data, TextRules.V2) == ["A", "shown", "B"]


@pytest.mark.parametrize(
    ("replacement", "given"),
    [(" ", [" "]), ("\t", []), ("\U0001f600", []), ("x\ty", ["x", " ", "y"])],
    ids=["a space", "a tab", "beyond U+FFFF", "a tab between letters"],
)
def test_v1_has_what_pdfium_makes_of_the_replacement(replacement, given):
    text = (b"\xfe\xff" + replacement.encode("utf-16-be")).hex().encode()
    data = page(
        b"BT /F1 10 Tf 100 700 Td /Span << /ActualText <" + text + b"> >> BDC (shown) Tj EMC ET"
    )
    assert glyphs(data, TextRules.V1) == given
    assert glyphs(data, TextRules.V2) == list("shown")


@pytest.mark.parametrize("shown", [b"(a   b) Tj", b"(a ) Tj (  b) Tj"])
def test_v1_has_one_glyph_for_spaces_one_after_another(shown):
    data = page(b"BT /F1 10 Tf 100 700 Td " + shown + b" ET")
    assert glyphs(data, TextRules.V1) == ["a", " ", "b"]
    assert glyphs(data, TextRules.V2) == ["a", " ", " ", " ", "b"]
    # It is the first of them: an "a" is 0.556 of the size wide.
    with pdfacts.open(data) as document:
        for rules in (TextRules.V1, TextRules.V2):
            space = pdfacts.glyphs(document, 0, rules=rules)[1]
            assert space.origin.x == pytest.approx(105.56, abs=0.001)


def test_an_empty_replacement_replaces_nothing():
    data = page(
        b"BT /F1 10 Tf 100 700 Td (A ) Tj /Span << /ActualText () >> BDC (shown) Tj EMC ( B) Tj ET"
    )
    assert words(data, TextRules.V1) == ["A", "shown", "B"]
    assert words(data, TextRules.V2) == ["A", "shown", "B"]


@pytest.mark.parametrize(
    ("apart", "back", "left_out"),
    [(300, 450, True), (150, 300, True), (120, 270, False)],
)
def test_v1_leaves_out_a_space_set_apart_and_joins_the_words_around_it(apart, back, left_out):
    """From the r to the 4 it is 0.128 of the size each time, less than the 0.15
    that ends a word: apart + 278, the width of the space, - back."""
    assert apart + 278 - back == 128
    data = page(b"BT /F1 10 Tf 100 700 Td [(r) %d ( ) %d (4)] TJ ET" % (-apart, back))
    assert glyphs(data, TextRules.V1) == (["r", "4"] if left_out else ["r", " ", "4"])
    assert words(data, TextRules.V1) == (["r4"] if left_out else ["r", "4"])
    assert glyphs(data, TextRules.V2) == ["r", " ", "4"]
    assert words(data, TextRules.V2) == ["r", "4"]


@pytest.mark.parametrize("ligature", ["\u0133", "\ufb13"])
def test_v1_keeps_some_ligatures(ligature):
    data = page(b"BT /F1 10 Tf 100 700 Td (A) Tj ET", to_unicode=to_unicode(ligature))
    assert glyphs(data, TextRules.V1) == glyphs(data, TextRules.V2) == [ligature]


def test_v1_spells_a_ligature_out_and_v2_has_the_character_of_the_font():
    data = page(
        b"BT /F1 10 Tf 100 700 Td (ArstB) Tj ET",
        to_unicode=to_unicode("\ufb01"),
    )
    assert words(data, TextRules.V1) == ["firstB"]
    assert words(data, TextRules.V2) == ["\ufb01rstB"]
