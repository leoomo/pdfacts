"""A public error carries no engine object in its __cause__ or __context__ (#272).

Each case makes an engine fail where core turns the failure into a public
error: by a file built to fail, or by an engine call made to raise an
EngineFailure that is itself raised from an engine's exception, as the
backends raise it.
"""

from __future__ import annotations

import pikepdf
import pytest

import pdfacts
from pdfacts import Limits, PdfactsError
from pdfacts.backends import pdfium as pdfium_backend
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.protocols import EngineFailure, FailureKind
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

PAGE = build(
    {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents 4 0 R >>",
        4: stream(b"0 0 m 10 10 l S"),
    },
    1,
)


def engine_free(error: BaseException) -> list[str]:
    """The objects of an engine or of pdfacts.backends reachable from `error`
    through __cause__ and __context__."""
    found, seen, stack = [], set(), [error]
    while stack:
        item = stack.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        module = type(item).__module__ or ""
        if module.startswith(("pikepdf", "pypdfium2", "pdfacts.backends")):
            found.append(f"{module}.{type(item).__name__}")
        stack += [item.__cause__, item.__context__]
    return found


def failing(kind: FailureKind = FailureKind.OTHER):
    def fail(*args, **kwargs):
        try:
            raise pikepdf.PdfError("the engine failed")
        except pikepdf.PdfError as error:
            raise EngineFailure(kind, str(error)) from error

    return fail


def opened_page() -> None:
    with pdfacts.open(PAGE, limits=Limits(max_forms_per_page=10)) as document:
        document.pages[0]


CASES = {
    "open: no PDF": (None, lambda: pdfacts.open(b"%PDF-1.7\n")),
    "recover: nothing to rebuild": (None, lambda: pdfacts.recover(b"%PDF-1.7\n")),
    "open: PDFium cannot open": (
        (pdfium_backend.PdfiumDocument, "open", failing(FailureKind.FORMAT)),
        lambda: pdfacts.open(PAGE),
    ),
    "open: a page PDFium cannot check": (
        (pdfium_backend.PdfiumDocument, "check_pages", failing(FailureKind.FORMAT)),
        lambda: pdfacts.open(PAGE),
    ),
    "a PDFium call": (
        (pdfium_backend.PdfiumDocument, "page_count", failing()),
        lambda: pdfacts.open(PAGE),
    ),
    "a QPDF call": (
        (qpdf_backend.QpdfDocument, "warnings", failing()),
        lambda: pdfacts.open(PAGE).warnings,
    ),
    "the form count": (
        (qpdf_backend.QpdfDocument, "parsed_streams", failing()),
        opened_page,
    ),
    "recover: QPDF cannot rebuild": (
        (qpdf_backend, "rewrite_recovered", failing()),
        lambda: pdfacts.recover(PAGE),
    ),
    "decrypt: QPDF cannot write": (
        (qpdf_backend, "rewrite_decrypted", failing()),
        lambda: pdfacts.decrypt(encrypt(PAGE, user="", owner="o")),
    ),
}


@pytest.mark.parametrize("name", list(CASES))
def test_a_public_error_carries_no_engine_object(monkeypatch, name):
    patch, call = CASES[name]
    if patch is not None:
        monkeypatch.setattr(*patch)
    with pytest.raises(PdfactsError) as raised:
        call()
    assert engine_free(raised.value) == []
