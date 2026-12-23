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


def test_v1_has_nothing_of_the_text_a_white_space_replaces():
    data = page(
        b"BT /F1 10 Tf 100 700 Td (A ) Tj /Span << /ActualText ( ) >> BDC (shown) Tj EMC ( B) Tj ET"
    )
    assert words(data, TextRules.V1) == ["A", "B"]
    assert words(data, TextRules.V2) == ["A", "shown", "B"]


def test_an_empty_replacement_replaces_nothing():
    data = page(
        b"BT /F1 10 Tf 100 700 Td (A ) Tj /Span << /ActualText () >> BDC (shown) Tj EMC ( B) Tj ET"
    )
    assert words(data, TextRules.V1) == ["A", "shown", "B"]
    assert words(data, TextRules.V2) == ["A", "shown", "B"]


def test_v1_leaves_out_a_space_set_apart_and_joins_the_words_around_it():
    """The space starts 0.3 of the size after the r, and the 4 moves back by
    0.45: from the r to the 4 it is 0.3 + 0.278 - 0.45 = 0.128, less than 0.15."""
    data = page(b"BT /F1 10 Tf 100 700 Td [(r) -300 ( ) 450 (4)] TJ ET")
    assert words(data, TextRules.V1) == ["r4"]
    assert words(data, TextRules.V2) == ["r", "4"]


def test_v1_spells_a_ligature_out_and_v2_has_the_character_of_the_font():
    data = page(
        b"BT /F1 10 Tf 100 700 Td (ArstB) Tj ET",
        to_unicode=b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap"
        b" /CMapName /X def /CMapType 2 def 1 begincodespacerange <00> <FF> endcodespacerange"
        b" 1 beginbfchar <41> <FB01> endbfchar endcmap end end",
    )
    assert words(data, TextRules.V1) == ["firstB"]
    assert words(data, TextRules.V2) == ["\ufb01rstB"]
