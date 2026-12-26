"""Synthetic documents and spans for the first-read text checks."""

import pytest

import pdfacts
from pdfacts.backends import qpdf
from synthetic.builder import build, stream


def test_short_text_arrays_do_not_need_a_second_tokenization(monkeypatch):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] "
            b"/Contents 4 0 R /Resources << /Font << /F 5 0 R >> >> >>",
            4: stream(b"BT /F 12 Tf 10 100 Td [(A) 10 (B)] TJ ET"),
            5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        },
        1,
    )
    original = qpdf._syntax_tokens
    scanned = []

    def record(data, start, end):
        scanned.append(end - start)
        return original(data, start, end)

    monkeypatch.setattr(qpdf, "_syntax_tokens", record)
    with pdfacts.open(data) as document:
        glyphs = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2)
        assert "".join(g.text for g in glyphs) == "AB"
    assert scanned == []


@pytest.mark.parametrize("size", [256, 257, 513])
@pytest.mark.parametrize("start", [0, 65536 - 256, 65536 - 1, 65536, 2 * 65536 - 97])
def test_number_runs_across_blocks(start, size):
    run = (b"+-.0123456789" * 40)[:size]
    data = b"x" * start + run + b"/"
    assert qpdf._first_unexcused_long_run(data) == (size if size > 256 else None)


@pytest.mark.parametrize("sep", [b" ", b"\0", b"\r", b"\n", b"\f", b"\t", b"% note\r\n"])
def test_reference_after_a_zero_generation_reference(sep):
    data = b"1 0 R 2 +10" + sep + b"R"
    detail = qpdf._check_syntax_span(
        data, 0, len(data), 3, 0, {1: {0}, 2: {0}}, stop_at_keyword=False, all_have_zero=True
    )
    assert detail is not None and "refers to 2 10 R" in detail


def test_wrong_zero_generation_still_checked():
    data = b"1 0 R"
    detail = qpdf._check_syntax_span(
        data, 0, len(data), 3, 0, {1: {1}}, stop_at_keyword=False, all_have_zero=False
    )
    assert detail is not None and "refers to 1 0 R" in detail


def test_long_number_inside_a_slot_without_references():
    data = b"x " + b"1" * 257 + b" /Name"
    detail = qpdf._check_syntax_span(
        data, 2, 259, 3, 0, {1: {0}}, stop_at_keyword=False, all_have_zero=True
    )
    assert detail is not None and "257 bytes" in detail


def test_plain_references_skip_only_spans_with_no_generation_to_check(monkeypatch):
    data = b"<< /Resources 1 0 R /Font 2 0 R >>"
    original = qpdf._span_tokens
    scanned = []

    def record(data, start, end):
        scanned.append(end - start)
        return original(data, start, end)

    monkeypatch.setattr(qpdf, "_span_tokens", record)
    detail = qpdf._check_syntax_span(
        data, 0, len(data), 3, 0, {1: {0}, 2: {0, 1}}, stop_at_keyword=True, all_have_zero=True
    )
    assert detail is None
    assert scanned == []
    detail = qpdf._check_syntax_span(
        data, 0, len(data), 3, 0, {1: {0}, 2: {1}}, stop_at_keyword=True, all_have_zero=False
    )
    assert detail is not None and "refers to 2 0 R" in detail
    assert scanned == [len(data)]
