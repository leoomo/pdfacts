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


def refused(data):
    with p.open(data) as doc:
        for reader in (p.glyphs, p.words, p.lines):
            result = reader(doc, 0, rules=p.TextRules.V1)
            assert isinstance(result, p.Unknown)
            assert result.reason == p.UnknownReason.UNREADABLE


@pytest.mark.parametrize("size", [32768, 60000])
def test_pdfium_only_selected_page(size):
    refused(b"x" * 1024 + page(b"(" + b"A" * size + b") Tj"))


@pytest.mark.parametrize("long_page", [4, 12])
def test_only_the_selected_page_can_veto_text(long_page):
    from test_page_tree_names import _split_tree

    objects = _split_tree()
    objects[long_page] = stream(b"BT /F1 0.01 Tf 10 10 Td (" + b"A" * 32768 + b") Tj ET")
    data = build(objects, 1)
    if long_page == 12:
        refused(data)
    else:
        with p.open(data) as doc:
            assert [g.text for g in p.glyphs(doc, 0)] == ["R"]


@pytest.mark.parametrize(
    "before,after", [(b">> " * 15, b""), (b"<< 1 ", b" >>"), (b"[ [1] n ", b" ]")]
)
def test_incomplete_walk(before, after):
    refused(page(before + b"(" + b"A" * 32768 + b") Tj" + after))


def test_string_form_operand():
    refused(page(b"(" + b"A" * 32768 + b") Tj", True).replace(b"/X Do", b"(X)Do"))


@pytest.mark.parametrize("array", [False, True])
def test_raw_crlf_consumes_both_bytes(array):
    operand = b"(" + b"A" * 32765 + b"\r\nB)"
    refused(page(b"[" + operand + b"] TJ" if array else operand + b" Tj"))


@pytest.mark.parametrize("middle", [b"\r", b"\n", b"\\\r\n", b"\\101", b"\\(", b"()"])
def test_boundary_retains_final_b(middle):
    n = 32766 - (0 if middle == b"\\\r\n" else 2 if middle == b"()" else 1)
    with p.open(page(b"(" + b"A" * n + middle + b"B) Tj")) as doc:
        assert p.glyphs(doc, 0)[-1].text == "B"


def test_unavailable_selected_copy(monkeypatch):
    from pdfacts.backends import pdfium

    monkeypatch.setattr(pdfium, "_bounded_copy", lambda copy: None)
    refused(b"x" * 1024 + page(b"(AB) Tj"))


def test_real_engine_error_is_not_a_completed_scan(monkeypatch):
    from pdfacts.backends.protocols import EngineFailure, FailureKind
    from pdfacts.backends.qpdf import QpdfDocument

    def fail(self, index):
        raise EngineFailure(FailureKind.OTHER, "scan failed")

    monkeypatch.setattr(QpdfDocument, "long_text_string", fail)
    with p.open(page(b"(AB) Tj")) as doc:
        with pytest.raises(p.EngineError, match="scan failed"):
            p.glyphs(doc, 0)


def test_selected_copy_deadline(monkeypatch, clock):
    from pdfacts.backends.pdfium import PdfiumDocument

    now = [0.0]
    clock(lambda: now[0])
    original = PdfiumDocument.selected_page

    def slow(self, index):
        data = original(self, index)
        now[0] = 2.0
        return data

    monkeypatch.setattr(PdfiumDocument, "selected_page", slow)
    with p.open(b"x" * 1024 + page(b"(AB) Tj"), limits=p.Limits(deadline_seconds=1)) as doc:
        with pytest.raises(p.LimitExceededError) as error:
            p.words(doc, 0)
        assert error.value.limit == "deadline_seconds"


def test_spent_original_scan_uses_selected_copy():
    with p.open(page(b"(" + b"A" * 32768 + b") Tj")) as doc:
        scan = doc._qpdf._string_checks
        scan.openings = scan.BOUND
        answer = p.glyphs(doc, 0)
        assert isinstance(answer, p.Unknown)
        assert answer.reason == p.UnknownReason.UNREADABLE
        assert "32768" in answer.detail
