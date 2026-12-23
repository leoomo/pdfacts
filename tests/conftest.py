"""What holds for every test."""

from __future__ import annotations

import pytest

from pdfacts.core import runtime


@pytest.fixture(autouse=True)
def nothing_left_to_close():
    """The documents earlier tests dropped are closed before a test begins, not
    by its first operation."""
    with runtime.engine():
        pass
