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
from pdfacts import (
    DamagedFileError,
    EngineError,
    Limits,
    PdfactsError,
    RecoveryFailedError,
)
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


# Name: what is patched, the call, and the public error with the detail the
# construction gives: "the engine failed" where the engine is made to fail;
# None where the engine's own message is the detail.
FAILED = "the engine failed"
CASES = {
    "open: no PDF": (None, lambda: pdfacts.open(b"%PDF-1.7\n"), DamagedFileError, None),
    "recover: nothing to rebuild": (
        None,
        lambda: pdfacts.recover(b"%PDF-1.7\n"),
        RecoveryFailedError,
        None,
    ),
    "open: PDFium cannot open": (
        (pdfium_backend.PdfiumDocument, "open", failing(FailureKind.FORMAT)),
        lambda: pdfacts.open(PAGE),
        DamagedFileError,
        FAILED,
    ),
    "open: a page PDFium cannot check": (
        (pdfium_backend.PdfiumDocument, "check_pages", failing(FailureKind.FORMAT)),
        lambda: pdfacts.open(PAGE),
        DamagedFileError,
        FAILED,
    ),
    "a PDFium call": (
        (pdfium_backend.PdfiumDocument, "page_count", failing()),
        lambda: pdfacts.open(PAGE),
        EngineError,
        FAILED,
    ),
    "a QPDF call": (
        (qpdf_backend.QpdfDocument, "warnings", failing()),
        lambda: pdfacts.open(PAGE).warnings,
        EngineError,
        FAILED,
    ),
    "the form count": (
        (qpdf_backend.QpdfDocument, "parsed_streams", failing()),
        opened_page,
        EngineError,
        FAILED,
    ),
    "recover: QPDF cannot rebuild": (
        (qpdf_backend, "rewrite_recovered", failing()),
        lambda: pdfacts.recover(PAGE),
        EngineError,
        FAILED,
    ),
    "decrypt: QPDF cannot write": (
        (qpdf_backend, "rewrite_decrypted", failing()),
        lambda: pdfacts.decrypt(encrypt(PAGE, user="", owner="o")),
        EngineError,
        FAILED,
    ),
}


@pytest.mark.parametrize("name", list(CASES))
def test_a_public_error_carries_no_engine_object(monkeypatch, name):
    patch, call, kind, detail = CASES[name]
    if patch is not None:
        monkeypatch.setattr(*patch)
    with pytest.raises(PdfactsError) as raised:
        call()
    assert type(raised.value) is kind
    if detail is not None:
        assert raised.value.detail == detail
    assert engine_free(raised.value) == []


def test_the_caller_s_own_context_is_kept():
    """recover() called while the caller handles an exception of its own: the
    public error's context is that exception, as Python sets it; pdfacts adds
    no cause."""
    own = ValueError("the caller's own")
    try:
        raise own
    except ValueError:
        with pytest.raises(RecoveryFailedError) as raised:
            pdfacts.recover(b"%PDF-1.7\n")
    assert raised.value.__context__ is own
    assert raised.value.__cause__ is None
