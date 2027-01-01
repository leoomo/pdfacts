"""Synthetic field trees with and without a back edge."""

import pytest

import pdfacts as p
from synthetic.builder import build
from test_forms import widget


def form(kids, roots=b"[6 0 R]", extra=None):
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields " + roots + b" >> >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /Resources <<>> "
            b"/MediaBox [0 0 200 200] /Annots [5 0 R] >>",
            5: widget(b"/Parent 6 0 R"),
            6: b"<< /T (a) /FT /Tx /Kids " + kids + b" >>",
            **(extra or {}),
        },
        1,
    )


@pytest.mark.parametrize(
    "kids,extra",
    [
        (b"[6 0 R 5 0 R]", {}),
        (b"[7 0 R 5 0 R]", {7: b"<< /Kids [6 0 R] >>"}),
        (b"8 0 R", {7: b"<< /Kids 8 0 R >>", 8: b"[7 0 R 5 0 R]"}),
    ],
)
def test_loop_prevents_even_a_partial_field_list(kids, extra):
    with p.open(form(kids, b"[6 0 R 9 0 R]", {9: b"<< /T (other) /FT /Tx >>", **extra})) as doc:
        for answer in (p.fields(doc), p.widgets(doc, 0)[0].field, p.fields(doc)):
            assert isinstance(answer, p.Unknown)
            assert answer.reason == p.UnknownReason.INVALID
            assert "loop" in answer.detail and "/Kids" in answer.detail


def test_repeated_completed_field_is_not_a_loop():
    with p.open(form(b"[5 0 R]", b"[6 0 R 6 0 R]")) as doc:
        assert len(p.fields(doc)) == 1


def test_fields_array_containing_itself_is_invalid():
    with p.open(form(b"[5 0 R]", b"7 0 R", {7: b"[7 0 R]"})) as doc:
        assert p.fields(doc).reason == p.UnknownReason.INVALID
