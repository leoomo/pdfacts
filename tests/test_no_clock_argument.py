"""open, decrypt, recover and EditSession.apply take no clock (#272).

The deadline reads a private clock that tests replace; a signature that
becomes permanent at 1.0 holds no argument for tests.
"""

from __future__ import annotations

import inspect

import pytest

import pdfacts

CALLS = {
    "open": pdfacts.open,
    "decrypt": pdfacts.decrypt,
    "recover": pdfacts.recover,
    "EditSession.apply": pdfacts.EditSession.apply,
}


@pytest.mark.parametrize("name", list(CALLS))
def test_no_argument_holds_a_clock(name):
    assert [p for p in inspect.signature(CALLS[name]).parameters if p.startswith("_")] == []


def test_a_clock_given_is_a_type_error():
    with pytest.raises(TypeError, match="_clock"):
        pdfacts.open(b"%PDF-1.7\n", _clock=lambda: 0.0)  # type: ignore[call-arg]
