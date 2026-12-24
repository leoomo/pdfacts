"""Which PDFium document handles a test loads, and which of them PDFium frees.

Only handles loaded while the watch runs count: the garbage collector can free
documents that earlier tests left behind at any moment of a later test. The files that
measure PDFium's substitute fonts before every page and set them back do not count;
test_text_substitutes.py has them.
"""

from __future__ import annotations

import ctypes
import gc
from collections.abc import Callable

import pypdfium2.raw

from pdfacts.backends import pdfium
from pdfacts.core import runtime


def collect() -> None:
    """Collect what nobody holds and close the documents among it, as the next
    operation of the library would."""
    gc.collect()
    with runtime.engine():
        pass


LENGTH = max(len(pdfium._BEFORE_SLANT), len(pdfium._BEFORE_UPSET))


def _of_the_fonts(data) -> bool:
    """Whether `data` is a file that measures or sets the substitute fonts."""
    start = bytes(data[:LENGTH])
    return start.startswith((pdfium._BEFORE_SLANT, pdfium._BEFORE_UPSET)) or (
        bytes(data[: len(pdfium._MEASURE) + 1]) == pdfium._MEASURE
    )


def _address(handle: object) -> int:
    return ctypes.cast(handle, ctypes.c_void_p).value or 0


class Handles:
    def __init__(self) -> None:
        self.loaded: set[int] = set()
        # The address of every handle of this test that PDFium was asked to free.
        self.freed: list[int] = []
        # What `on_free` returned at each of those.
        self.seen: list[object] = []

    def owns(self, handle: object) -> bool:
        """Whether `handle` was loaded while the watch runs."""
        return _address(handle) in self.loaded


def watch(monkeypatch, on_free: Callable[[], object] | None = None) -> Handles:
    """Record the loads and frees from now on; `on_free` runs before each free."""
    collect()
    handles = Handles()
    load, free = pypdfium2.raw.FPDF_LoadMemDocument64, pypdfium2.raw.FPDF_CloseDocument

    def loading(data, *args):
        handle = load(data, *args)
        if handle and not _of_the_fonts(data):
            handles.loaded.add(_address(handle))
        return handle

    def freeing(handle):
        if _address(handle) in handles.loaded:
            handles.freed.append(_address(handle))
            if on_free is not None:
                handles.seen.append(on_free())
        return free(handle)

    monkeypatch.setattr(pypdfium2.raw, "FPDF_LoadMemDocument64", loading)
    monkeypatch.setattr(pypdfium2.raw, "FPDF_CloseDocument", freeing)
    return handles


class AnnotHandles:
    def __init__(self) -> None:
        self.opened: list[int] = []
        self.closed: list[int] = []


def watch_annots(monkeypatch) -> AnnotHandles:
    """Record the annotation handles PDFium gives and closes from now on.

    A NULL handle is not recorded, since nothing closes it.
    """
    collect()
    handles = AnnotHandles()
    get, close = pypdfium2.raw.FPDFPage_GetAnnot, pypdfium2.raw.FPDFPage_CloseAnnot

    def getting(*args):
        annot = get(*args)
        if annot:
            handles.opened.append(_address(annot))
        return annot

    def closing(annot):
        if _address(annot) in handles.opened:
            handles.closed.append(_address(annot))
        return close(annot)

    monkeypatch.setattr(pypdfium2.raw, "FPDFPage_GetAnnot", getting)
    monkeypatch.setattr(pypdfium2.raw, "FPDFPage_CloseAnnot", closing)
    return handles
