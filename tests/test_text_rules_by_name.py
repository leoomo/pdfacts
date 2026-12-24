"""`rules` of glyphs, words and lines is given by name only (#272).

Every other option of the interface already is; given by position, it
raises Python's TypeError.
"""

from __future__ import annotations

import pytest

import pdfacts
from pdfacts import TextRules
from synthetic.builder import build, stream

PAGE = build(
    {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents 4 0 R >>",
        4: stream(b"0 0 m 10 10 l S"),
    },
    1,
)
READERS = {"glyphs": pdfacts.glyphs, "words": pdfacts.words, "lines": pdfacts.lines}


@pytest.mark.parametrize("name", list(READERS))
def test_rules_by_position_is_a_type_error(name):
    with pdfacts.open(PAGE) as document:
        with pytest.raises(TypeError, match="positional"):
            READERS[name](document, 0, TextRules.V2)  # type: ignore[misc]


@pytest.mark.parametrize("name", list(READERS))
def test_rules_by_name(name):
    with pdfacts.open(PAGE) as document:
        assert READERS[name](document, 0, rules=TextRules.V2) == ()
