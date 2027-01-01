"""Synthetic page tree with two entries for the same object."""

import pytest

import pdfacts as p
from synthetic.builder import build, stream


def repeated_page() -> bytes:
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 2 /Kids [3 0 R 3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
            b"/Resources << /Font << /F 4 0 R >> >> /Contents 5 0 R >>",
            4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            5: stream(b"BT /F 12 Tf 10 10 Td (a) Tj ET"),
        },
        1,
    )


@pytest.mark.parametrize("reader", [p.glyphs, p.words, p.lines])
@pytest.mark.parametrize("rules", [p.TextRules.V2, p.TextRules.V3])
def test_repeated_page_has_no_reliable_content_identity(reader, rules):
    with p.open(repeated_page()) as doc:
        for index in (0, 1):
            answer = reader(doc, index, rules=rules)
            assert isinstance(answer, p.Unknown)
            assert answer.reason == p.UnknownReason.UNREADABLE
            assert "page tree" in answer.detail
            assert answer.detail == p.paths(doc, index).detail


def test_first_rule_set_still_reads_the_repeated_page():
    with p.open(repeated_page()) as doc:
        for index in (0, 1):
            assert [w.text for w in p.words(doc, index, rules=p.TextRules.V1)] == ["a"]
