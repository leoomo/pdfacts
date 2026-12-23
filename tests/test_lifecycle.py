"""The lifecycle of a document: copying, close(), threads and processes.

Issues #205 and #209. Files are built with the byte-level builder; expected
values come from how they were built (AGENTS.md, rule 2).
"""

from __future__ import annotations

import copy
import gc
import os
import pickle
import subprocess
import sys
import threading
import types

import pikepdf
import pypdfium2
import pytest

import pdfacts
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

PAGE_CONTENT = b"BT /F1 12 Tf 10 50 Td (hello lifecycle) Tj ET"
PLAIN = build(
    {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        4: stream(PAGE_CONTENT),
        5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    },
    1,
)


@pytest.mark.parametrize("kind", ["Document", "Page", "Pages"])
@pytest.mark.parametrize("operation", [copy.copy, copy.deepcopy])
def test_a_document_and_its_pages_cannot_be_copied(kind, operation):
    with pdfacts.open(PLAIN) as document:
        target = {"Document": document, "Page": document.pages[0], "Pages": document.pages}[kind]
        with pytest.raises(TypeError) as raised:
            operation(target)
        assert "neither copied nor pickled" in str(raised.value)


@pytest.mark.parametrize("kind", ["Document", "Page", "Pages"])
def test_a_document_and_its_pages_cannot_be_pickled(kind):
    with pdfacts.open(PLAIN) as document:
        target = {"Document": document, "Page": document.pages[0], "Pages": document.pages}[kind]
        with pytest.raises(TypeError) as raised:
            pickle.dumps(target)
        assert "neither copied nor pickled" in str(raised.value)


@pytest.mark.parametrize("rendered", [False, True], ids=["no render", "after render"])
def test_close_lets_go_of_the_input_bytes_and_the_password(rendered):
    """After close(), while the Document object itself is still alive, neither
    the input bytes nor the password is reachable from it — checked through
    gc.get_referents from the Document, without reading private names."""
    data, secret = _make_inputs()
    document = pdfacts.open(data, password=secret)
    assert _contains(document, data), "the open document does not hold the input bytes"
    assert _contains(document, secret), "the open document does not hold the password"
    if rendered:
        document.pages[0].render(1.0)  # the drawing document renders too
    document.close()
    gc.collect()

    assert not _contains(document, data), "the closed document still holds the input bytes"
    assert not _contains(document, secret), "the closed document still holds the password"
    # What a closed document answers per the conventions, it still answers.
    assert document.closed is True
    document.close()  # a further close does nothing
    for member in (
        lambda: document.page_count,
        lambda: document.object_count,
        lambda: document.pages,
        lambda: document.warnings,
    ):
        with pytest.raises(pdfacts.ClosedError):
            member()


def _make_inputs():
    """Fresh, uninterned bytes and password str of their own, created in a
    frame that returns and leaves no reference on it."""
    payload = bytes(bytearray(PLAIN))
    secret = "".join(chr(0xE0 + (i % 20)) for i in range(40))
    data = encrypt(payload, user=secret, owner="owner-pass")
    del payload
    return data, secret


def _contains(root, target) -> bool:
    """Whether `target` (by identity) is reachable from `root` through object
    attributes and containers, without walking into module globals or types."""
    seen = set()
    stack = [(root, 0)]
    while stack:
        item, depth = stack.pop()
        if id(item) in seen or depth > 10:
            continue
        seen.add(id(item))
        if item is target:
            return True
        if isinstance(item, (type, types.ModuleType)):
            continue
        for referent in gc.get_referents(item):
            if isinstance(referent, dict) and "__name__" in referent and "__doc__" in referent:
                continue  # a module's or class's namespace dict
            stack.append((referent, depth + 1))
    return False


def handles(monkeypatch) -> list[str]:
    """What is closed from here on, in order: PDFium's and QPDF's documents."""
    closed: list[str] = []
    for kind, name in ((pypdfium2.PdfDocument, "PDFium"), (pikepdf.Pdf, "QPDF")):
        real = kind.close

        def close(self, real=real, name=name):
            closed.append(name)
            return real(self)

        monkeypatch.setattr(kind, "close", close)
    return closed


def test_the_bytes_live_until_pdfium_has_closed_both_documents(monkeypatch):
    """PDFium reads from the bytes it was given for as long as a document is open."""
    data = bytes(bytearray(PLAIN))
    document = pdfacts.open(data)
    document.pages[0].render(1.0)
    held: list[bool] = []
    real = pypdfium2.PdfDocument.close

    def close(self):
        # From PDFium's side: QPDF, where it could open the file, holds them too.
        held.append(_contains(document._pdfium, data))
        real(self)

    monkeypatch.setattr(pypdfium2.PdfDocument, "close", close)
    document.close()
    assert held == [True, True]
    assert not _contains(document, data)


@pytest.mark.parametrize("kind", [pypdfium2.PdfDocument, pikepdf.Pdf], ids=["PDFium", "QPDF"])
@pytest.mark.parametrize("error", [KeyboardInterrupt(), RuntimeError("e")], ids=repr)
def test_a_close_that_breaks_off_still_closes_the_rest(kind, error, monkeypatch):
    """The first of an engine's two documents fails to close. An interrupt goes
    up, and closing again finishes what it left; an engine's failure is an
    EngineError, once everything else is closed."""
    data, secret = _make_inputs()
    document = pdfacts.open(data, password=secret)
    document.pages[0].render(1.0)
    closed = handles(monkeypatch)
    recorded = kind.close
    failed: list[object] = []

    def close(self):
        if not failed:
            failed.append(self)
            raise error
        recorded(self)

    monkeypatch.setattr(kind, "close", close)
    interrupted = isinstance(error, KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt if interrupted else pdfacts.EngineError):
        document.close()
    assert document.closed
    if interrupted:
        document.close()
        assert not _contains(document, data)
        assert not _contains(document, secret)
        assert closed.count("QPDF" if kind is pikepdf.Pdf else "PDFium") >= 2
    assert {"PDFium", "QPDF"} <= set(closed)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="the platform has no os.fork")
def test_a_fork_waits_for_the_engine_call_of_another_thread():
    """Another thread holds the engine when the process forks, and lets it go
    only some time after the fork was begun. The child opens a file; an alarm
    ends it if it finds the lock held."""
    done = subprocess.run(
        [sys.executable, "-c", FORK_PROBE], input=PLAIN, capture_output=True, timeout=60
    )
    assert (done.returncode, done.stdout) == (0, b"1 page"), done.stderr.decode()


FORK_PROBE = r"""
import os, signal, sys, threading, time
import pdfacts
from pdfacts.core import runtime

data = sys.stdin.buffer.read()
held, forking = threading.Event(), threading.Event()

def hold():
    with runtime.engine():
        held.set()
        forking.wait()
        time.sleep(0.2)

# Registered after pdfacts' own, so run before it.
os.register_at_fork(before=forking.set)
thread = threading.Thread(target=hold)
thread.start()
held.wait()
child = os.fork()
if child == 0:
    signal.alarm(20)
    with pdfacts.open(data) as document:
        os.write(1, b"%d page" % document.page_count)
    os._exit(0)
thread.join()
sys.exit(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))
"""


def test_a_read_that_has_begun_when_the_document_closes(monkeypatch):
    """The page is read, then another thread closes the document: the glyphs
    still have to be asked for."""
    document = pdfacts.open(PLAIN)
    real = document._page

    def page(index):
        found = real(index)
        thread = threading.Thread(target=document.close)
        thread.start()
        thread.join(timeout=30)
        assert document.closed
        return found

    monkeypatch.setattr(document, "_page", page)
    with pytest.raises(pdfacts.ClosedError):
        pdfacts.glyphs(document, 0)


def test_reads_in_other_threads_while_the_document_closes():
    """Each read of each thread gives its result or ClosedError."""
    rounds, repeats = 15, 5
    outcomes: list[str] = []
    for _ in range(rounds):
        document = pdfacts.open(PLAIN)
        reads = [
            lambda document=document: document.pages[0].geometry,
            lambda document=document: pdfacts.glyphs(document, 0),
            lambda document=document: pdfacts.widgets(document, 0),
            lambda document=document: document.pages[0].render(1.0),
        ]
        ready = threading.Barrier(len(reads) + 1)

        def reader(read, ready=ready) -> None:
            ready.wait(timeout=30)
            for _ in range(repeats):
                try:
                    read()
                    outcomes.append("result")
                except pdfacts.ClosedError:
                    outcomes.append("closed")
                except Exception as error:  # noqa: BLE001 - the test is that there is none
                    outcomes.append(repr(error))

        threads = [threading.Thread(target=reader, args=(read,)) for read in reads]
        for thread in threads:
            thread.start()
        ready.wait(timeout=30)
        document.close()
        for thread in threads:
            thread.join(timeout=30)
            assert not thread.is_alive()
    assert len(outcomes) == rounds * repeats * 4
    assert set(outcomes) <= {"result", "closed"}
