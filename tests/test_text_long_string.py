"""Synthetic one-byte Helvetica strings at PDFium's per-string boundary."""

import pytest

import pdfacts as p
from synthetic.builder import build, stream


def page(show, form=False):
    content = b"BT /F 0.01 Tf 10 10 Td " + show + b" ET"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
            b"<< /Font << /F 4 0 R >> /XObject << /X 6 0 R >> >> /Contents 5 0 R >>",
            4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            5: stream(b"/X Do" if form else content),
            6: stream(content, b"/Type /XObject /Subtype /Form /BBox [0 0 612 792]"),
        },
        1,
    )


@pytest.mark.parametrize(
    "prefix,suffix,unit,form",
    [
        (b"(", b") Tj", b"A", False),
        (b"[<", b">] TJ", b"41", True),
        (b"(", b") '", b"A", False),
        (b"0 0 (", b') "', b"A", False),
    ],
)
def test_v1_refuses_long_show(prefix, suffix, unit, form):
    n = 32768
    with p.open(page(prefix + unit * n + suffix, form)) as doc:
        for reader in (p.glyphs, p.words, p.lines):
            answer = reader(doc, 0, rules=p.TextRules.V1)
            assert isinstance(answer, p.Unknown)
            assert answer.reason == p.UnknownReason.UNREADABLE
            assert str(n) in answer.detail
        for rules in (p.TextRules.V2, p.TextRules.V3):
            assert len(p.glyphs(doc, 0, rules=rules)) == n


def test_v1_limit_before_unknown():
    with p.open(
        page(b"(" + b"A" * 32769 + b") Tj"), limits=p.Limits(max_items_per_page=32768)
    ) as doc:
        with pytest.raises(p.LimitExceededError) as error:
            p.glyphs(doc, 0, rules=p.TextRules.V1)
        assert error.value.found == 32769


def test_boundary_applies_to_one_string_only():
    with p.open(page(b"[(" + b"A" * 32767 + b")(A)] TJ")) as doc:
        assert len(p.glyphs(doc, 0, rules=p.TextRules.V1)) == 32768
