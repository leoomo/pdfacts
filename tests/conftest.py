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


@pytest.fixture
def clock(monkeypatch):
    """clock(read) makes `read` the clock that the deadline of each later
    call reads, in place of time.monotonic (#272)."""

    def replace(read):
        monkeypatch.setattr("pdfacts.core.document._now", read)

    return replace


@pytest.fixture
def started():
    """The runtime started, as open() starts it before any page is read: the
    tests that call a backend directly read pages with the font policy that the
    substitute fonts depend on (docs/conventions.md, "Fonts")."""
    runtime.start()
